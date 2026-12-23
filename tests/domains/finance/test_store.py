"""app/domains/finance/store.py's statements: the tenant is in every one, and a replace is one transaction. Statement shape only (no live Postgres): it proves the SQL
text and parameters, not the table's constraints."""
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal

import pytest

from app.domains.finance import store
from app.domains.finance.ports import LedgerInUseError, StatementRefusedError
from app.domains.finance.rules.reconciliation import (
    BankLine,
    Direction,
    Invoice,
    InvoiceKind,
)
from app.domains.finance.rules.statements import Statement


class _Cursor:
    def __init__(self, rows):
        self._rows = rows

    async def fetchall(self):
        return self._rows

    async def fetchone(self):
        return self._rows[0] if self._rows else None


class _Connection:
    def __init__(self, rows=(), by_statement=None):
        self.statements: list[tuple[str, list]] = []
        self._rows = list(rows)
        self._by_statement = by_statement or {}  # a piece of SQL -> the rows that statement returns

    async def execute(self, sql, params):
        self.statements.append((sql, list(params)))
        return _Cursor(next((rows for piece, rows in self._by_statement.items() if piece in sql), self._rows))


def _bind(monkeypatch, conn):
    @asynccontextmanager
    async def get_connection():
        yield conn

    monkeypatch.setattr(store, "get_connection", get_connection)


async def test_every_read_names_the_tenant(monkeypatch):
    conn = _Connection()
    _bind(monkeypatch, conn)

    await store.vendor_names("ecorp")
    await store.invoices("ecorp")
    await store.bank_lines("ecorp", date(2026, 11, 30))
    await store.rejected_rows("ecorp")

    assert all("tenant = %s" in sql and params[0] == "ecorp" for sql, params in conn.statements)
    assert conn.statements[2][1] == ["ecorp", date(2026, 11, 30)]
    assert "posted <= %s" in conn.statements[2][0]


async def test_amounts_come_back_as_decimals_never_floats(monkeypatch):
    _bind(monkeypatch, _Connection([("L1", date(2026, 11, 2), "1873.40", "USD", "m", "ACME", "out", "main", "")]))

    [line] = await store.bank_lines("ecorp", date(2026, 11, 30))

    assert line.amount == Decimal("1873.40")
    assert isinstance(line.amount, Decimal)


async def test_replace_ledger_deletes_then_inserts_every_row_for_the_one_tenant(monkeypatch):
    conn = _Connection()
    _bind(monkeypatch, conn)
    invoices = [Invoice("ERP-1", "acme", "INV-0001", Decimal("100.00"), "USD")]
    lines = [BankLine("L1", date(2026, 11, 2), Decimal("100.00"), "USD", "INV-0001", "ACME CORP")]

    await store.replace_ledger("ecorp", {"acme": ["Acme Corp", "ACME CORP SG"]}, invoices, lines, [("B1", "bank_b", "amount is missing")])

    kinds = [sql.split()[0] for sql, _ in conn.statements]
    assert kinds == ["SELECT"] * 2 + ["DELETE"] * 4 + ["INSERT"] * 5  # the tenant lock and the open holds are looked at first, then the swap
    assert all(params[0] == "ecorp" for _, params in conn.statements)
    assert all("%s" in sql and "ecorp" not in sql for sql, _ in conn.statements)  # parameters, never values in the text


async def test_replace_ledger_refuses_and_deletes_nothing_while_an_open_action_points_at_a_row_it_would_remove(monkeypatch):
    conn = _Connection(by_statement={"FROM fin_pending_actions": [(7,), (9,)]})
    _bind(monkeypatch, conn)

    with pytest.raises(LedgerInUseError, match="7, 9"):
        await store.replace_ledger("ecorp", {}, [], [], [])

    assert {sql.split()[0] for sql, _ in conn.statements} == {"SELECT"}, "nothing was deleted"
    sql, params = conn.statements[-1]
    assert "status = 'open'" in sql and params[0] == "ecorp"


async def test_import_ledger_deletes_no_invoice_line_or_alias_and_every_statement_names_the_tenant(monkeypatch):
    conn = _Connection()
    _bind(monkeypatch, conn)
    invoices = [Invoice("ERP-1", "acme", "INV-0001", Decimal("100.00"), "USD")]
    lines = [BankLine("L1", date(2026, 11, 2), Decimal("100.00"), "USD", "INV-0001", "ACME CORP")]

    await store.import_ledger("ecorp", {"acme": ["Acme Corp"]}, invoices, lines, [("B1", "bank_b", "amount is missing")])

    text = " ".join(sql for sql, _ in conn.statements)
    assert "DELETE FROM fin_invoices" not in text and "DELETE FROM fin_bank_lines" not in text and "DELETE FROM fin_vendor_names" not in text
    assert all(params[0] == "ecorp" for _, params in conn.statements)
    assert all("ecorp" not in sql for sql, _ in conn.statements)
    inserts = {sql.split("(")[0].strip() for sql, _ in conn.statements if sql.startswith("INSERT")}
    assert inserts == {"INSERT INTO fin_vendor_names", "INSERT INTO fin_invoices", "INSERT INTO fin_bank_lines", "INSERT INTO fin_rejected_rows"}
    assert all("ON CONFLICT" in sql for sql, _ in conn.statements if sql.startswith("INSERT"))


async def test_import_ledger_reads_the_database_to_tell_an_unchanged_line_from_a_changed_one(monkeypatch):
    posted = date(2026, 11, 2)
    stored = [("L1", posted, "100.00", "USD", "INV-0001", "ACME CORP", "out", "main", ""), ("L2", posted, "55.00", "USD", "INV-0002", "ACME CORP", "out", "main", "")]
    conn = _Connection(by_statement={"RETURNING id": [], "FROM fin_bank_lines": stored})  # both inserts hit an existing row
    _bind(monkeypatch, conn)
    same = BankLine("L1", posted, Decimal("100.00"), "USD", "INV-0001", "ACME CORP")
    rewritten = BankLine("L2", posted, Decimal("56.00"), "USD", "INV-0002", "ACME CORP")  # the same id, another amount

    result = await store.import_ledger("ecorp", {}, [], [same, rewritten], [])

    assert (result.lines_added, result.lines_unchanged, result.lines_conflicting) == (0, 1, ("L2",))
    assert not any(sql.startswith("UPDATE") for sql, _ in conn.statements), "a posted line is never rewritten"


async def test_direction_account_kind_and_dates_are_read_back_as_the_domain_types(monkeypatch):
    posted = date(2026, 11, 2)
    _bind(monkeypatch, _Connection([("L1", posted, "42.00", "EUR", "refund", "ACME", "in", "ops-eur", "DE89370400440532013000")]))
    [line] = await store.bank_lines("ecorp", date(2026, 11, 30))
    assert (line.direction, line.account, line.counterparty_account) == (Direction.IN, "ops-eur", "DE89370400440532013000")

    _bind(monkeypatch, _Connection([("C-1", "acme", "CN-0001", "42.00", "EUR", "credit_note", date(2026, 11, 1), date(2026, 12, 1))]))
    [credit] = await store.invoices("ecorp")
    assert (credit.kind, credit.issued, credit.due) == (InvoiceKind.CREDIT_NOTE, date(2026, 11, 1), date(2026, 12, 1))


async def test_a_line_that_arrives_again_on_another_account_is_a_conflict_not_a_duplicate_row(monkeypatch):
    posted = date(2026, 11, 2)
    conn = _Connection(by_statement={"RETURNING id": [], "FROM fin_bank_lines": [("L1", posted, "100.00", "USD", "INV-0001", "ACME CORP", "out", "main", "")]})
    _bind(monkeypatch, conn)
    elsewhere = BankLine("L1", posted, Decimal("100.00"), "USD", "INV-0001", "ACME CORP", Direction.OUT, "ops-usd")

    result = await store.import_ledger("ecorp", {}, [], [elsewhere], [])

    assert result.lines_conflicting == ("L1",)


async def test_every_write_takes_the_tenants_lock_first_so_two_imports_never_interleave(monkeypatch):
    conn = _Connection(by_statement={"RETURNING period_end": [(date(2026, 11, 30),)]})
    _bind(monkeypatch, conn)
    line = BankLine("L1", date(2026, 11, 2), Decimal("1.00"), "USD", "m", "c")
    statement = Statement("main", "USD", date(2026, 11, 1), date(2026, 11, 30), Decimal("10.00"), Decimal("9.00"))

    for write in (
        lambda: store.import_ledger("ecorp", {}, [], [line], []),
        lambda: store.import_statement("ecorp", statement, [line]),
        lambda: store.replace_ledger("ecorp", {}, [], [], []),
    ):
        conn.statements.clear()
        await write()
        first_sql, first_params = conn.statements[0]
        assert "pg_advisory_xact_lock" in first_sql and first_params == ["ecorp"]


async def test_a_line_the_ledger_already_has_is_no_change_so_the_same_statement_can_come_in_again(monkeypatch):
    conn = _Connection(by_statement={"RETURNING id": []})
    _bind(monkeypatch, conn)
    posted = date(2026, 11, 2)
    conn._by_statement["FROM fin_bank_lines WHERE tenant = %s AND id = ANY"] = [("L1", posted, "1.00", "USD", "m", "c", "out", "main", "")]

    result = await store.import_ledger("ecorp", {}, [], [BankLine("L1", posted, Decimal("1.00"), "USD", "m", "c")], [])

    assert (result.lines_added, result.lines_unchanged, result.lines_conflicting) == (0, 1, ())


async def test_a_line_on_file_without_the_account_gets_it_from_the_same_line_read_again_and_nothing_else_changes(monkeypatch):
    posted = date(2026, 11, 2)
    conn = _Connection(by_statement={"RETURNING id": [], "FROM fin_bank_lines WHERE tenant = %s AND id = ANY": [("L1", posted, "1.00", "USD", "m", "c", "out", "main", "")]})
    _bind(monkeypatch, conn)

    result = await store.import_ledger("ecorp", {}, [], [BankLine("L1", posted, Decimal("1.00"), "USD", "m", "c", Direction.OUT, "main", "DE89370400440532013000")], [])

    assert (result.lines_added, result.lines_unchanged, result.lines_conflicting) == (0, 1, ())
    [(sql, params)] = [(q, p) for q, p in conn.statements if q.startswith("UPDATE fin_bank_lines")]
    assert "SET counterparty_account = %s" in sql and "counterparty_account = ''" in sql, "only an empty account is ever filled: one on file is never replaced"
    assert params == ["DE89370400440532013000", "ecorp", "L1"]


async def test_a_line_on_file_with_an_account_is_not_touched_by_a_later_file_with_another_one(monkeypatch):
    posted = date(2026, 11, 2)
    conn = _Connection(by_statement={"RETURNING id": [], "FROM fin_bank_lines WHERE tenant = %s AND id = ANY": [("L1", posted, "1.00", "USD", "m", "c", "out", "main", "DE89370400440532013000")]})
    _bind(monkeypatch, conn)

    result = await store.import_ledger("ecorp", {}, [], [BankLine("L1", posted, Decimal("1.00"), "USD", "m", "c", Direction.OUT, "main", "NL91ABNA0417164300")], [])

    assert result.lines_conflicting == ("L1",)
    assert not [q for q, _ in conn.statements if q.startswith("UPDATE fin_bank_lines")]


async def test_a_statement_already_on_file_with_other_balances_is_refused_not_replaced(monkeypatch):
    conn = _Connection(by_statement={"RETURNING period_end": [], "FROM fin_statements WHERE": [("USD", date(2026, 11, 1), "10.00", "8.00")]})
    _bind(monkeypatch, conn)
    statement = Statement("main", "USD", date(2026, 11, 1), date(2026, 11, 30), Decimal("10.00"), Decimal("9.00"))

    with pytest.raises(StatementRefusedError, match="already on file with other balances"):
        await store.import_statement("ecorp", statement, [])
