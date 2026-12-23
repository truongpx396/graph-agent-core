"""A statement file as the finance module takes it: read, named for the ledger, and checked before anything is stored. No store here, so a file can be checked (`make finance-statement`
with `--check`) on a machine with no database.

A file may hold several statements (a camt.053 of a quarter, an MT940 of two accounts). Each is checked against its own balances (`statements.statement_refusal`), and the file is the unit a person
fixes: if any one does not foot, none is stored. The file's own name for an account (an IBAN) is not the ledger's label for it (`main`, `ops-usd`); the person says which is which, and a file with
several accounts and no saying is refused rather than guessed.
"""
from collections.abc import Mapping
from dataclasses import dataclass

from app.domains.finance.rules.reconciliation import BankLine
from app.domains.finance.rules.statement_files import (
    CsvOptions,
    ParsedStatement,
    StatementFileError,
    parse_statement_file,
)
from app.domains.finance.rules.statements import (
    Statement,
    chain_gaps,
    statement_refusal,
)


@dataclass(frozen=True)
class CheckedStatement:
    parsed: ParsedStatement
    label: str  # the ledger's name for the account
    statement: Statement
    lines: tuple[BankLine, ...]
    refusal: str | None  # why it does not add up; None when it does


@dataclass(frozen=True)
class FileCheck:
    statements: tuple[CheckedStatement, ...]
    gaps: tuple[str, ...]  # where this file's statements of one account do not join (`chain_gaps`)

    @property
    def ok(self) -> bool:
        return all(c.refusal is None for c in self.statements)

    def refusals(self) -> list[str]:
        return [f"{c.label} ending {c.statement.end}: {c.refusal}" for c in self.statements if c.refusal]


def _label(account: str, accounts: Mapping[str, str], count: int) -> str:
    if account in accounts:
        return accounts[account]
    if not accounts and count == 1:
        return "main"
    raise StatementFileError(f"the file has account {account!r} and the ledger is not told what to call it: name it with --account {account}=<label> (for example main)")


def check_statement_file(name: str, raw: bytes, accounts: Mapping[str, str] | None = None, csv_options: CsvOptions | None = None) -> FileCheck:
    """Read a file and say, for each statement in it, whether it adds up. Raises `StatementFileError` for a file nobody can read as a statement."""
    named = dict(accounts or {})
    if csv_options is not None:
        named.setdefault(csv_options.account, csv_options.account)  # a CSV's account is already the ledger's label
    parsed = parse_statement_file(name, raw, csv_options)
    checked: list[CheckedStatement] = []
    distinct = len({p.account for p in parsed})  # a quarter's statements of one account are one account
    for p in parsed:
        label = _label(p.account, named, distinct)
        statement, lines = p.for_ledger(label)
        checked.append(CheckedStatement(p, label, statement, tuple(lines), statement_refusal(statement, lines, len(p.unread))))
    return FileCheck(tuple(checked), tuple(chain_gaps([c.statement for c in checked])))
