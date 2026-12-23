"""A finance ledger loaded with the seeded sample month, for the tests of the tools and the use cases."""
from datetime import UTC, date, datetime

import pytest

from app.core.config import settings
from app.domains.finance import usecases
from app.domains.finance.ports import (
    action_store,
    callback_store,
    ledger_store,
    payment_run_store,
    payment_screen_store,
)
from app.domains.finance.usecases import load_ledger
from app.ports.outbound.mail import mail_store
from scripts.tools.finance_load import load
from tests.fakes.actions import InMemoryActionStore
from tests.fakes.callbacks import InMemoryCallbackStore
from tests.fakes.documents import InMemoryObjectStore
from tests.fakes.ledger import InMemoryLedgerStore
from tests.fakes.mail import InMemoryMailStore
from tests.fakes.payment_runs import InMemoryPaymentRunStore
from tests.fakes.payment_screen import InMemoryPaymentScreenStore

CONFIG = {"configurable": {"ctx": {"tenant": "ecorp", "principal": "controller", "claims": {}}}}
NOVEMBER = {"start": "2026-11-01", "end": "2026-11-30"}


@pytest.fixture
async def ledger():
    fake = InMemoryLedgerStore()
    with ledger_store.overriding(fake):
        await load("ecorp")
        yield fake


@pytest.fixture
def load_rows():
    return load_ledger


@pytest.fixture
def actions():
    fake = InMemoryActionStore()
    with action_store.overriding(fake):
        yield fake


@pytest.fixture
def mailbox(callbacks):
    """The team mailbox with one message the checks filed as vendor billing (`VB-1`) and one filed as a complaint (`CO-1`): what a bank-details hold may name, and what it may not.
    It brings an empty contact store: a bank-details hold reads the vendor's contacts to see whether they moved around the email (pattern 196)."""
    fake = InMemoryMailStore()
    fake.seed("ecorp", "VB-1", category="vendor_bank_change", sender="billing@umbrella.example")
    fake.seed("ecorp", "CO-1", category="complaint")
    with mail_store.overriding(fake):
        yield fake


@pytest.fixture
def callbacks():
    fake = InMemoryCallbackStore()
    with callback_store.overriding(fake):
        yield fake


EMAIL_AT = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
FIRST_LOAD = datetime(2026, 9, 1, tzinfo=UTC)


@pytest.fixture
async def phoned(ledger, mailbox, callbacks):
    """What lets a callback count (docs/TOOL_PATTERNS.md 196): Umbrella's phone on file since the first load of vendors, and the vendor's email `VB-1` received on 2026-12-10."""
    mailbox.seed("ecorp", "VB-1", category="vendor_bank_change", sender="billing@umbrella.example", received_at=EMAIL_AT)
    await callbacks.import_contacts("ecorp", {"umbrella": [("phone", "5550100")]}, FIRST_LOAD)
    return callbacks


async def confirm_by_phone(by: str = "maya", mail: str = "VB-1", phone: str = "555-0100", *, confirmed: bool = True, call: str = "tc-callback"):
    """A person's recorded phone call, through the use case (the tool is a thin wrapper over it)."""
    return await usecases.record_callback("ecorp", by, mail, phone, "the vendor said so", call, confirmed=confirmed)


@pytest.fixture
def runs():
    fake = InMemoryPaymentRunStore()
    with payment_run_store.overriding(fake):
        yield fake


@pytest.fixture
def outbox():
    """The object store the bank file is put in, in memory."""
    from app.ports.outbound import storage

    fake = InMemoryObjectStore()
    with storage.object_store.overriding(fake):
        yield fake


@pytest.fixture
def screen_store():
    fake = InMemoryPaymentScreenStore()
    with payment_screen_store.overriding(fake):
        yield fake


DE = "DE89370400440532013000"
GB = "GB82WEST12345698765432"
NOW = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)


@pytest.fixture
async def ready(ledger, actions, callbacks, screen_store, runs, outbox, mailbox, monkeypatch):
    """The seeded month, a paying account for USD and EUR, and the vendors' accounts on file (acme and umbrella, paid on them before)."""
    monkeypatch.setattr(settings, "finance_payer_name", "Northbridge for Ecorp")
    monkeypatch.setattr(settings, "finance_payer_accounts", f"EUR={DE}:COBADEFFXXX,USD={GB}")
    monkeypatch.setattr(settings, "finance_drop_prefix", "finance-drop")
    await usecases.import_vendor_accounts("ecorp", [("acme", "DE75512108001245126199", date(2026, 10, 15)), ("umbrella", "FR1420041010050500013M02606", date(2026, 10, 15))])
    return outbox


async def run(ids=("ERP-110",), due_by=None, now=NOW, by="controller"):
    return await usecases.prepare_run("ecorp", by, list(ids), due_by, now=now)

