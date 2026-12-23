"""The finance drop folder against a REAL object store (RustFS, the image the dev stack runs) and a REAL Postgres (scripts/jobs/finance_drop.py).

The unit tests drive the processor over in-memory fakes; this runs the adapters the finance-jobs container runs on: the object store's recursive prefix listing and its delete, and the Postgres store's idempotent
imports. Only the team channel and the run starter are fakes (they need the front door). Self-skips (never fails) without Docker, like every `integration` test."""
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from pathlib import Path

import psycopg
import pytest

from app.adapters.outbound.minio import object_store as minio_adapter
from app.core.config import settings
from app.domains.finance import store
from app.domains.finance.ports import action_store, ledger_store, payment_screen_store
from app.ports.outbound import storage
from app.ports.outbound.notify import team_channel
from scripts.jobs import finance_drop as drop
from tests.containers import ensure_object_store, ensure_postgres
from tests.fakes.team_channel import RecordingTeamChannel
from tests.integration.schema_reapply import reapply

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[2]
MT940 = (REPO / "scenarios" / "statements" / "german-mt940.sta").read_bytes()
BILLS = (REPO / "scenarios" / "ledger" / "bills-us.csv").read_bytes()
NOW = datetime(2026, 12, 14, 9, 30, 5, tzinfo=UTC)


class Starter:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def start(self, **kwargs):
        self.calls.append(kwargs)
        return "started"


@pytest.fixture
def store_endpoint() -> str:
    return ensure_object_store()["endpoint"]  # a sync fixture: the helper runs its own loop


@pytest.fixture
def appdata_url() -> str:
    return ensure_postgres()["appdata_database_url"]


@pytest.fixture
async def world(monkeypatch, store_endpoint, appdata_url):
    for script in ("39-finance-ledger.sql", "40-finance-actions.sql", "43-finance-statements.sql", "45-finance-payment-screen.sql", "46-finance-tidy.sql", "47-finance-callbacks.sql", "48-finance-payment-runs.sql"):
        await reapply(appdata_url, script)

    @asynccontextmanager
    async def get_connection():
        async with await psycopg.AsyncConnection.connect(appdata_url) as conn:
            yield conn

    monkeypatch.setattr(store, "get_connection", get_connection)
    monkeypatch.setattr(settings, "finance_drop_format", "us")  # the bill export in scenarios/ledger writes US dates and numbers
    monkeypatch.setattr(settings, "finance_drop_currency", "USD")
    bucket = f"finance-{uuid.uuid4().hex[:12]}"
    for name, value in {"MINIO_ENDPOINT": store_endpoint, "MINIO_ACCESS_KEY": "minioadmin", "MINIO_SECRET_KEY": "minioadmin", "MINIO_SECURE": False, "MINIO_BUCKET": bucket}.items():
        monkeypatch.setattr(minio_adapter, name, value)
    monkeypatch.setattr(minio_adapter, "_client", None)
    monkeypatch.setattr(minio_adapter, "_bucket_ready", False)
    channel = RecordingTeamChannel()
    with ledger_store.overriding(store), action_store.overriding(store), payment_screen_store.overriding(store), team_channel.overriding(channel), storage.object_store.overriding(minio_adapter.MinioObjectStore()):
        yield minio_adapter.MinioObjectStore(), channel


async def test_a_statement_and_a_bill_file_dropped_in_the_object_store_are_stored_told_and_moved_and_a_repeat_changes_nothing(world):
    files, channel = world
    tenant = f"t-{uuid.uuid4().hex}"
    files.upload_bytes("finance-drop/inbox/statements/german.sta", MT940)
    files.upload_bytes("finance-drop/inbox/bills/bills-us.csv", BILLS)
    starter, attempts = Starter(), {}

    moved = await drop.process_inbox(tenant, attempts=attempts, now=NOW, starter=starter)

    assert moved == 2 and files.list_keys("finance-drop/inbox/") == [], "both files left the inbox"
    assert sorted(files.list_keys("finance-drop/done/")) == [
        "finance-drop/done/bills/20261214T093005-bills-us.csv",
        "finance-drop/done/bills/20261214T093005-bills-us.csv.txt",
        "finance-drop/done/statements/20261214T093005-german.sta",
        "finance-drop/done/statements/20261214T093005-german.sta.txt",
    ]
    assert files.download_bytes("finance-drop/done/statements/20261214T093005-german.sta") == MT940
    assert len(await store.bank_lines(tenant, date(2030, 1, 1))) > 0 and len(await store.invoices(tenant)) == 5
    assert sorted(n["severity"] for n in channel.posted) == ["info", "info"]
    [call] = starter.calls
    assert call["playbook"] == "daily-bank-check" and call["ref"].startswith("check-2026-")

    stored = len(await store.bank_lines(tenant, date(2030, 1, 1)))
    files.upload_bytes("finance-drop/inbox/statements/german.sta", MT940)
    channel.posted.clear()
    again = Starter()
    assert await drop.process_inbox(tenant, attempts=attempts, now=NOW, starter=again) == 1
    assert channel.posted == [] and again.calls == [], "the same file again adds, tells and starts nothing"
    assert len(await store.bank_lines(tenant, date(2030, 1, 1))) == stored


async def test_a_tampered_statement_in_the_object_store_is_refused_with_its_reason_beside_it_and_nothing_stored(world):
    files, channel = world
    tenant = f"t-{uuid.uuid4().hex}"
    files.upload_bytes("finance-drop/inbox/statements/tampered.sta", MT940.replace(b"D480,00", b"D470,00"))

    await drop.process_inbox(tenant, attempts={}, now=NOW, starter=Starter())

    assert files.list_keys("finance-drop/inbox/") == []
    assert files.list_keys("finance-drop/refused/") == [
        "finance-drop/refused/statements/20261214T093005-tampered.sta",
        "finance-drop/refused/statements/20261214T093005-tampered.sta.txt",
    ]
    assert b"10.00" in files.download_bytes("finance-drop/refused/statements/20261214T093005-tampered.sta.txt")
    assert await store.bank_lines(tenant, date(2030, 1, 1)) == []
    assert [n["severity"] for n in channel.posted] == ["critical"]


async def test_an_inbox_in_a_bucket_that_does_not_exist_yet_is_empty_not_an_error(world):
    files, _ = world

    assert await drop.process_inbox("t", attempts={}, now=NOW, starter=Starter()) == 0
    assert files.list_keys("finance-drop/inbox/") == []
