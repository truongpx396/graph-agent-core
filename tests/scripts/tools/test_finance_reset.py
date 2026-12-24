"""`make finance-reset` (scripts/tools/finance_reset.py): the finance demo put back to its start, from any step.

What the demo's steps write is what a second walk trips on: a hold left open leaves bills out of the next run, a statement is "already on file", the daily check "had already been started". So the reset
must reach every place a step writes, say whose rows it deletes (the tenant's, and only what the demo made outside the finance tables), and load the books again in an order that works. The statements are
checked by shape here, as the mail demo's are (they do not prove a real delete); the command itself was run against the live stack."""
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from app.core.config import settings
from app.core.system_runs import SUBMISSION_DIGEST
from app.platform import sql_store
from app.ports.outbound import checkpointing as checkpointing_port
from app.ports.outbound import retrieval, storage
from scripts.tools import finance_demo, finance_reset
from tests.fakes.documents import InMemoryObjectStore

SCHEMA = Path(__file__).resolve().parents[3] / "postgres-init"
SQL = "\n".join(p.read_text(encoding="utf-8") for p in sorted(SCHEMA.glob("*.sql")))


def _columns(table: str) -> str:
    created = re.search(rf"CREATE TABLE (?:IF NOT EXISTS )?{table} \((.*?)\n\);", SQL, re.S)
    assert created, f"{table} is not created by any schema script"
    return created.group(1)


def test_every_table_the_finance_module_creates_is_in_the_reset_so_a_new_one_is_not_left_behind():
    created = set(re.findall(r"CREATE TABLE (?:IF NOT EXISTS )?(fin_\w+)", SQL))

    assert created == set(finance_reset.LEDGER_TABLES) and len(created) == 12


@pytest.mark.parametrize("table", [*finance_reset.LEDGER_TABLES, "tool_call_dedup", "answer_trails", "chat_sessions", "team_notices", "mail_items", "mail_cursors"])
def test_every_table_the_reset_deletes_from_has_a_tenant_column(table):
    """The statements name the tenant: a table that cannot say whose a row is would fail half way through."""
    assert re.search(r"^\s*tenant\s", _columns(table), re.M), table


def test_the_reset_deletes_the_tenants_ledger_and_from_every_other_table_only_what_the_demo_made():
    scope = finance_reset.scope("ecorp", "team@orbitly.example", ["sysrun:t1"])
    by_table = {table: (where, params) for table, where, params in scope}

    assert [table for table, _, _ in scope][: len(finance_reset.LEDGER_TABLES)] == list(finance_reset.LEDGER_TABLES)
    for table, where, params in scope:
        assert where.startswith("tenant = %s") and params[0] == "ecorp", table
        if table not in finance_reset.LEDGER_TABLES:
            assert where != "tenant = %s", f"{table} would be deleted by tenant alone: the tenant's other domains share it"
    assert by_table["chat_sessions"][1] == ("ecorp", ["sysrun:t1"]) and "thread_id = ANY" in by_table["tool_call_dedup"][0]
    assert "domain = 'finance'" in by_table["team_notices"][0] and "channel = 'team-mailbox'" in by_table["team_notices"][0]
    assert "route_domain = 'finance' OR route_domain IS NULL" in by_table["mail_items"][0], "finance's mail and what was held back (no route); a support email stays"
    assert [t for t, _, _ in scope].index("fin_payment_run_lines") < [t for t, _, _ in scope].index("fin_payment_runs"), "the child table first: its foreign key"


def test_the_reset_gives_back_the_claim_a_system_run_made_with_the_digest_the_runtime_uses():
    """tests/agent/runtime/test_system_runs.py shows that a start whose conversation was deleted is refused while the claim stands: this is the value that releases it."""
    assert finance_reset.SUBMISSION_DIGEST is SUBMISSION_DIGEST


def test_a_reset_outside_a_development_stack_does_nothing(monkeypatch, capsys):
    monkeypatch.setattr(settings, "environment", "prod")
    monkeypatch.setattr(finance_reset, "clear_rows", lambda *a, **k: pytest.fail("rows were touched"))

    with pytest.raises(SystemExit) as stopped:
        finance_reset.main([])

    assert stopped.value.code == 2 and "development stack only" in capsys.readouterr().err


def test_the_drop_folder_is_emptied_whole_and_a_dry_run_only_counts(monkeypatch):
    monkeypatch.setattr(finance_reset, "wire", lambda: None)
    store = InMemoryObjectStore()
    for key in ("finance-drop/inbox/bills/bills.csv", "finance-drop/done/vendors/20261216T0533-vendors.csv", "finance-drop/outbox/run-abc.xml", "other-prefix/keep.txt"):
        store.upload_bytes(key, b"x")

    with storage.object_store.overriding(store):
        assert finance_reset.clear_drop_folder(dry_run=True) == 3 and len(store.objects) == 4
        assert finance_reset.clear_drop_folder(dry_run=False) == 3

    assert list(store.objects) == ["other-prefix/keep.txt"]


@pytest.fixture
def books(monkeypatch, tmp_path):
    """The reload with the drop folder and the accounts as fakes. `took` is the jobs container: it reads the inbox when the reset waits."""
    monkeypatch.setattr(finance_reset, "wire", lambda: None)
    monkeypatch.setattr(finance_demo, "wire", lambda: None)
    monkeypatch.setattr(finance_reset, "WORK_DIR", tmp_path)
    store = InMemoryObjectStore()
    seen: dict[str, Any] = {"container_up": True, "accounts_called_with_inbox": None, "pool_closed": 0}

    def sleep(_seconds: float) -> None:
        if seen["container_up"]:
            for key in [k for k in store.objects if "/inbox/" in k]:
                store.objects[key.replace("/inbox/", "/done/")] = store.objects.pop(key)

    async def accounts(tenant: str) -> tuple[int, list[str]]:
        seen["accounts_called_with_inbox"] = [k for k in store.objects if "/inbox/" in k]
        return 3, []

    async def close_pool() -> None:
        # Never the real one: it closes the process's pool, which a test earlier on the same xdist worker may have left open on a loop that is gone (a CancelledError that came and went with the order).
        seen["pool_closed"] += 1

    monkeypatch.setattr(finance_reset.time, "sleep", sleep)
    monkeypatch.setattr(finance_demo, "record_accounts", accounts)
    monkeypatch.setattr(sql_store, "close_pool", close_pool)
    with storage.object_store.overriding(store):
        yield store, seen


def test_the_books_are_reloaded_vendors_and_bills_first_and_the_accounts_only_after_the_container_has_read_them(books):
    """`make finance-demo-accounts` before the drop recorded 0 accounts and said nothing: an account is refused for a vendor the books do not have yet."""
    store, seen = books

    problems = finance_reset.reload_books("ecorp", wait_seconds=30)

    assert problems == []
    assert seen["accounts_called_with_inbox"] == [], "the accounts were recorded while the files still waited in the inbox"
    assert seen["pool_closed"] == 1, "the accounts' own event loop ends here: a pool left open on it hangs the process"
    assert sorted(store.objects) == [
        "finance-drop/done/bills/bills.csv",
        "finance-drop/done/vendors/vendors.csv",
    ], "the two named files, never the directory (a statement left there from step 5 would be taken as today's), and never the phone swap"


def test_a_container_that_is_not_running_is_said_and_no_account_is_recorded(books):
    store, seen = books
    seen["container_up"] = False

    problems = finance_reset.reload_books("ecorp", wait_seconds=0)

    assert len(problems) == 1 and "make finance-jobs-up" in problems[0]
    assert seen["accounts_called_with_inbox"] is None and sorted(k.split("/")[1] for k in store.objects) == ["inbox", "inbox"]


def test_a_file_the_container_refused_is_the_reloads_problem_not_a_silent_empty_ledger(books):
    store, _ = books
    store.upload_bytes("finance-drop/refused/bills/20261216T0533-bills.csv", b"x")
    store.upload_bytes("finance-drop/refused/bills/20261216T0533-bills.csv.txt", b"why")

    problems = finance_reset.reload_books("ecorp", wait_seconds=30)

    assert problems == ["the books were refused: 20261216T0533-bills.csv (the note beside each says why, in the drop folder's refused/)"]


def test_refused_accounts_are_the_reloads_problem_with_the_vendor_and_the_reason(books, monkeypatch):
    async def refused(tenant: str) -> tuple[int, list[str]]:
        return 0, ["PayStream: not a vendor in the books"]

    monkeypatch.setattr(finance_demo, "record_accounts", refused)

    assert finance_reset.reload_books("ecorp", wait_seconds=30) == ["accounts refused: PayStream: not a vendor in the books"]


# --- the answer cache ---------------------------------------------------------------------------------------------------------


class _Cache:
    """The answer cache port: records who it was asked to forget, and can be down."""

    def __init__(self, *, down: bool = False) -> None:
        self.asked: list[tuple[str, str, bool]] = []
        self.down = down

    async def forget_domain(self, tenant: str, domain: str, *, dry_run: bool = False) -> int:
        if self.down:
            raise ConnectionError("redis is down")
        self.asked.append((tenant, domain, dry_run))
        return 4


class _Checkpoints:
    def __init__(self) -> None:
        self.opened = 0

    async def open(self) -> None:
        self.opened += 1

    async def close(self) -> None:
        pass

    async def delete_thread(self, thread: str) -> None:
        pass


@pytest.fixture
def no_conversations(monkeypatch):
    """`clear_rows` over a ledger with no conversation in it: every SELECT finds nothing, and the statements it runs are kept so a test can tell a delete from a count."""
    statements: list[str] = []

    class _Cursor:
        async def fetchall(self) -> list[Any]:
            return []

        async def fetchone(self) -> tuple[int]:
            return (0,)

    class _Connection:
        async def execute(self, sql: str, params: Any = None) -> _Cursor:
            statements.append(sql)
            return _Cursor()

        @asynccontextmanager
        async def transaction(self):
            yield

    @asynccontextmanager
    async def connection():
        yield _Connection()

    async def close_pool() -> None:
        pass  # never the real one (see `books`)

    monkeypatch.setattr(finance_reset, "wire", lambda: None)
    monkeypatch.setattr(sql_store, "get_connection", connection)
    monkeypatch.setattr(sql_store, "close_pool", close_pool)
    return statements


async def test_the_reset_empties_the_tenants_finance_answers_from_the_cache_and_says_how_many(no_conversations):
    """A cached answer replays a step with no tool run, so a step tried twice would show the cache and not the agent."""
    cache, checkpoints = _Cache(), _Checkpoints()

    with retrieval.answer_cache.overriding(cache), checkpointing_port.checkpointing.overriding(checkpoints):
        counts, threads = await finance_reset.clear_rows("ecorp", "team@orbitly.example", dry_run=False)

    assert cache.asked == [("ecorp", "finance", False)]
    assert counts["answer_cache"] == 4 and threads == 0
    assert any(sql.startswith("DELETE FROM fin_bank_lines") for sql in no_conversations), "the ledger was cleared in the same run"


async def test_a_dry_run_counts_the_cached_answers_and_deletes_nothing(no_conversations):
    cache = _Cache()

    with retrieval.answer_cache.overriding(cache):
        counts, _ = await finance_reset.clear_rows("ecorp", "team@orbitly.example", dry_run=True)

    assert cache.asked == [("ecorp", "finance", True)] and counts["answer_cache"] == 4
    assert not any(sql.startswith("DELETE") for sql in no_conversations)


async def test_a_cache_that_cannot_be_reached_stops_the_reset_before_any_row_is_deleted_so_it_can_be_run_again(no_conversations):
    """The cache fails open for a turn; for the reset an uncleared cache is the one thing it was asked not to leave, and the rows stay for the next run."""
    checkpoints = _Checkpoints()

    with retrieval.answer_cache.overriding(_Cache(down=True)), checkpointing_port.checkpointing.overriding(checkpoints), pytest.raises(ConnectionError):
        await finance_reset.clear_rows("ecorp", "team@orbitly.example", dry_run=False)

    assert not any(sql.startswith("DELETE") for sql in no_conversations) and checkpoints.opened == 0


# --- how the command ends ---------------------------------------------------------------------------------------------------


class _LeftError(Exception):
    def __init__(self, code: int) -> None:
        self.code = code


@pytest.fixture
def left(monkeypatch):
    """`os._exit` as an exception that carries the code, so a test can see how the command ended without ending itself."""
    def exit_(code: int) -> None:
        raise _LeftError(code)

    monkeypatch.setattr(finance_reset.os, "_exit", exit_)


def test_a_finished_reset_leaves_with_code_zero_without_the_interpreters_teardown(monkeypatch, left):
    """A full run ended with `libc++abi: ... recursive_mutex lock failed` and `Abort trap: 6` about one time in four, after the work was done, and make reported an error."""
    monkeypatch.setattr(finance_reset, "main", lambda argv=None: None)

    with pytest.raises(_LeftError) as ended:
        finance_reset.run([])

    assert ended.value.code == 0


@pytest.mark.parametrize(("raised", "code"), [(SystemExit(2), 2), (SystemExit(1), 1), (SystemExit(None), 0), (SystemExit(0), 0)])
def test_a_reset_that_stopped_keeps_its_exit_code(monkeypatch, left, raised, code):
    def stopped(argv=None):
        raise raised

    monkeypatch.setattr(finance_reset, "main", stopped)

    with pytest.raises(_LeftError) as ended:
        finance_reset.run([])

    assert ended.value.code == code


def test_an_exit_that_carries_a_message_prints_it_and_fails(monkeypatch, left, capsys):
    def stopped(argv=None):
        raise SystemExit("A table is missing")

    monkeypatch.setattr(finance_reset, "main", stopped)

    with pytest.raises(_LeftError) as ended:
        finance_reset.run([])

    assert ended.value.code == 1 and "A table is missing" in capsys.readouterr().err


def test_a_wrong_option_is_argparses_usage_error_with_code_two(left, capsys):
    with pytest.raises(_LeftError) as ended:
        finance_reset.run(["--not-an-option"])

    assert ended.value.code == 2 and "usage:" in capsys.readouterr().err
