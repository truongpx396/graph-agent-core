"""`record_action` and `open_actions` (app/domains/finance/store.py): the tenant is in every statement, a refused insert reads the existing row back, and nothing is interpolated.
Statement shape only (no live Postgres): it proves the SQL text and parameters, not the table's UNIQUE constraints (tests/integration holds those with a real database)."""
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.domains.finance import store


class _Cursor:
    def __init__(self, rows):
        self._rows = rows

    async def fetchone(self):
        return self._rows[0] if self._rows else None

    async def fetchall(self):
        return self._rows


class _Connection:
    """Answers each `execute` with the next queued result set."""

    def __init__(self, *answers):
        self.statements: list[tuple[str, list]] = []
        self._answers = list(answers)

    async def execute(self, sql, params):
        self.statements.append((sql, list(params)))
        return _Cursor(self._answers.pop(0) if self._answers else [])


def _bind(monkeypatch, conn):
    @asynccontextmanager
    async def get_connection():
        yield conn

    monkeypatch.setattr(store, "get_connection", get_connection)


ARGS = ("ecorp", "controller", "hold_payment", "ERP-115", "likely_duplicate", Decimal("1180.00"), "USD", "hold_payment:ERP-115", "call-1")


async def test_a_new_action_is_inserted_with_its_tenant_and_both_keys(monkeypatch):
    conn = _Connection([(7,)])
    _bind(monkeypatch, conn)

    assert await store.record_action(*ARGS) == (7, True)

    [(sql, params)] = conn.statements
    assert "INSERT INTO fin_pending_actions" in sql and "ON CONFLICT DO NOTHING RETURNING id" in sql
    assert params[0] == "ecorp" and "call-1" in params and "hold_payment:ERP-115" in params
    assert params[4] == Decimal("1180.00") and isinstance(params[4], Decimal), "the amount goes as a Decimal, never a float"


async def test_a_refused_insert_reads_back_the_row_that_holds_either_key_for_the_same_tenant(monkeypatch):
    conn = _Connection([], [(3,)])
    _bind(monkeypatch, conn)

    assert await store.record_action(*ARGS) == (3, False)

    sql, params = conn.statements[1]
    assert sql.startswith("SELECT id FROM fin_pending_actions WHERE tenant = %s AND (idempotency_key = %s OR tool_call_id = %s)")
    assert params == ["ecorp", "hold_payment:ERP-115", "call-1"]


async def test_a_refusal_with_no_row_to_read_back_is_an_error_not_a_made_up_id(monkeypatch):
    _bind(monkeypatch, _Connection([], []))

    with pytest.raises(RuntimeError, match="no row holds its keys"):
        await store.record_action(*ARGS)


async def test_the_open_list_is_scoped_to_the_tenant_and_to_open_rows_and_returns_decimals(monkeypatch):
    conn = _Connection([(1, "hold_payment", "ERP-115", "likely_duplicate", "1180.00", "USD", "controller", None, None)])
    _bind(monkeypatch, conn)

    [action] = await store.open_actions("ecorp", "hold_payment")

    sql, params = conn.statements[0]
    assert "tenant = %s" in sql and "status = 'open'" in sql and params[0] == "ecorp" and params[1:] == ["hold_payment", "hold_payment"]
    assert action.amount == Decimal("1180.00") and isinstance(action.amount, Decimal)


async def test_the_holds_on_an_invoice_are_every_status_in_one_tenant_with_who_released_them_and_why(monkeypatch):
    released = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
    conn = _Connection([(3, "hold_payment", "ERP-9", "bank_details_changed", "1240.00", "EUR", "controller", None, "mail:VB-1", "released", "sam", released, "the vendor confirmed")])
    _bind(monkeypatch, conn)

    [hold] = await store.holds_on("ecorp", "ERP-9")

    [(sql, params)] = conn.statements
    assert "tenant = %s" in sql and "invoice_id = %s" in sql and "kind = 'hold_payment'" in sql and "status = 'open'" not in sql, "released holds are read too"
    assert params == ["ecorp", "ERP-9"], "nothing is interpolated, and the tenant is a parameter"
    assert (hold.status, hold.released_by, hold.released_at, hold.release_reason, hold.amount) == ("released", "sam", released, "the vendor confirmed", Decimal("1240.00"))


async def test_the_evidence_goes_into_the_insert_as_the_last_parameter(monkeypatch):
    conn = _Connection([(7,)])
    _bind(monkeypatch, conn)

    await store.record_action(*ARGS, evidence="mail:VB-1")

    [(sql, params)] = conn.statements
    assert "evidence) VALUES" in sql and params[-1] == "mail:VB-1" and params[0] == "ecorp"


async def test_a_release_changes_only_an_open_hold_of_this_tenant_and_frees_its_key(monkeypatch):
    conn = _Connection([(5,), (2,)])
    _bind(monkeypatch, conn)

    assert await store.release_holds("ecorp", "ERP-115", "approver", "different invoice") == [2, 5]

    [(sql, params)] = conn.statements
    assert "SET status = 'released'" in sql and "tenant = %s" in sql and "kind = 'hold_payment'" in sql and "status = 'open'" in sql
    assert "idempotency_key = idempotency_key || '#released-' || id::text" in sql and "RETURNING id" in sql
    assert params == ["approver", "different invoice", "ecorp", "ERP-115"], "nothing is interpolated, and the tenant is a parameter"


async def test_the_daily_count_is_one_persons_holds_in_one_tenant_since_a_time(monkeypatch):
    conn = _Connection([(3,)])
    _bind(monkeypatch, conn)
    since = datetime(2026, 12, 11, tzinfo=UTC)

    assert await store.holds_proposed_since("ecorp", "controller", since) == 3

    [(sql, params)] = conn.statements
    assert "tenant = %s" in sql and "kind = 'hold_payment'" in sql and "proposed_by = %s" in sql and "created_at >= %s" in sql
    assert params == ["ecorp", "controller", since] and "status" not in sql, "a released hold still counts"


async def test_the_span_is_asked_for_one_tenant_and_an_empty_ledger_is_none(monkeypatch):
    conn = _Connection([(date(2026, 11, 11), date(2026, 11, 30))], [(None, None)])
    _bind(monkeypatch, conn)

    assert await store.bank_line_span("ecorp") == (date(2026, 11, 11), date(2026, 11, 30))
    assert await store.bank_line_span("empty") is None
    assert conn.statements[0][1] == ["ecorp"] and "tenant = %s" in conn.statements[0][0]
