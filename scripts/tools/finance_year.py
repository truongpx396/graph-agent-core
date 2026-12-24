"""The one-year test: what the rules do over a year of a company's own statements, scored against what its own people decided (docs/TOOL_PATTERNS.md 191, docs/FINANCE_CONTROL.md).

A month of made-up data scores 1.00 and proves only that the rules still do what they were written to do. What settles whether they are right is a year of real files and the answers of the
team that reconciled it by hand. This command is that measurement, and it needs no database:

    make finance-year ARGS="--statements 2026-*.sta 2026-*.xml --invoices invoices.csv --vendors vendors.csv --write-answers answers.csv"
    (a person corrects answers.csv: it holds what the rules decided, so the work is the corrections, not the typing)
    make finance-year ARGS="--statements ... --invoices invoices.csv --vendors vendors.csv --answers answers.csv"

Files are read as `finance_statement` reads them (the same options), every statement must foot, and a year's statements must join: each opens where the one before closed. Then each line is
decided by the rules and compared with the answer. Two numbers matter most. A **clean match** is a payment the rules settle without asking a person; the share of those the people agree with
is the accuracy that counts, and a clean match the people disagree with is a wrong payment recorded as right (`--max-wrong-clean`, default 0, fails the run). A line the rules **leave** that
the people placed costs time, not correctness: it is counted as a miss.

`--synthetic` runs the same path over a made-up year (`finance_year_data`): a regression guard at the scale of a year, not an accuracy claim.

Input files (CSV with a header row):  invoices: id, vendor, number, amount, currency, kind (invoice | credit_note; blank is invoice), issued, due.  vendors: vendor, name (one row per name).
answers: line_id, outcome (matched | partial | duplicate | unmatched), invoices (ERP ids, `;` between). Exit codes: 0 passed, 1 a statement does not foot or a clean match is wrong, 2 an input
cannot be read. Nothing a bank wrote is printed unless `--explain`.
"""
import argparse
import csv
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from app.domains.finance.rules.ledger_files import (
    InvoiceOptions,
    LedgerFileError,
    read_invoice_file,
    read_vendor_file,
)
from app.domains.finance.rules.reconciliation import (
    BankLine,
    Decision,
    Direction,
    Invoice,
    Outcome,
    VendorDirectory,
    reconcile,
)
from app.domains.finance.rules.statement_files import (
    CSV_PRESETS,
    CsvOptions,
    StatementFileError,
)
from app.domains.finance.rules.statements import chain_gaps
from app.domains.finance.usecases import CheckedStatement, check_statement_file
from scripts.tools.finance_sample import Truth, score
from scripts.tools.finance_statement import (
    accounts_from,
    add_file_arguments,
    csv_options_from,
)
from scripts.tools.finance_year_data import ACCOUNTS, build_year, statement_files


class InputError(ValueError):
    """An input file cannot be read as what it should be; the message says which row."""


@dataclass(frozen=True)
class Disagreement:
    line_id: str
    rules: Outcome
    rules_invoices: tuple[str, ...]
    people: Outcome
    people_invoices: tuple[str, ...]
    clean: bool  # the rules settled it without asking anyone
    reason: str


@dataclass(frozen=True)
class YearReport:
    files: int
    statements: int
    lines: int
    first: date | None
    last: date | None
    refusals: tuple[str, ...]
    gaps: tuple[str, ...]
    conflicts: tuple[str, ...]
    notes: int
    decisions: tuple[Decision, ...]
    answered: int
    unanswered: int
    clean: int  # lines the rules settled without asking a person, among the answered
    clean_agreed: int
    wrong: tuple[Disagreement, ...]  # the rules placed it and the people did not agree
    missed: tuple[Disagreement, ...]  # the rules left it and the people placed it
    per_outcome: dict[str, dict[str, float | int]]


def assess(
    files: Sequence[tuple[str, bytes]],
    invoices: Sequence[Invoice],
    vendors: Mapping[str, Sequence[str]],
    answers: Truth | None = None,
    accounts: Mapping[str, str] | None = None,
    csv_options: CsvOptions | None = None,
) -> YearReport:
    """Read every file, check every statement, decide every line, and (with answers) compare. Raises `StatementFileError` for a file nobody can read as a statement."""
    checked: list[CheckedStatement] = []
    for name, raw in files:
        checked += check_statement_file(name, raw, accounts, csv_options).statements
    seen: dict[str, BankLine] = {}
    conflicts: list[str] = []
    for c in checked:
        if c.refusal is not None:
            continue
        for ln in c.lines:
            if ln.id in seen and seen[ln.id] != ln:
                conflicts.append(ln.id)  # the same bank id with other content in two files: the first is kept, a person looks
            seen.setdefault(ln.id, ln)
    decisions = reconcile(list(seen.values()), invoices, VendorDirectory({v: list(n) for v, n in vendors.items()}))
    wrong: list[Disagreement] = []
    missed: list[Disagreement] = []
    clean = clean_agreed = 0
    scored: Truth = {}
    if answers is not None:
        for d in decisions:
            if d.line_id not in answers:
                continue
            scored[d.line_id] = answers[d.line_id]
            people, people_invoices = answers[d.line_id]
            agree = d.outcome is people and (d.outcome is Outcome.UNMATCHED or d.invoice_ids == people_invoices)
            is_clean = d.outcome is Outcome.MATCHED and not d.needs_review
            clean += is_clean
            clean_agreed += is_clean and agree
            if not agree:
                item = Disagreement(d.line_id, d.outcome, d.invoice_ids, people, people_invoices, is_clean, d.reason)
                (missed if d.outcome is Outcome.UNMATCHED else wrong).append(item)
    days = [ln.posted for ln in seen.values()]
    return YearReport(
        files=len(files),
        statements=len(checked),
        lines=len(seen),
        first=min(days) if days else None,
        last=max(days) if days else None,
        refusals=tuple(f"{c.label} ending {c.statement.end}: {c.refusal}" for c in checked if c.refusal),
        gaps=tuple(chain_gaps([c.statement for c in checked])),
        conflicts=tuple(conflicts),
        notes=sum(len(c.parsed.notes) for c in checked),
        decisions=tuple(decisions),
        answered=len(scored),
        unanswered=len(decisions) - len(scored),
        clean=clean,
        clean_agreed=clean_agreed,
        wrong=tuple(wrong),
        missed=tuple(missed),
        per_outcome=score([d for d in decisions if d.line_id in scored], scored) if answers is not None else {},
    )


def verdict(report: YearReport, max_wrong_clean: int, min_clean_share: float) -> list[str]:
    """Why the run fails, in words; empty when it passes."""
    problems = [f"a statement does not foot: {r}" for r in report.refusals]
    wrong_clean = [w for w in report.wrong if w.clean]
    if len(wrong_clean) > max_wrong_clean:
        problems.append(f"{len(wrong_clean)} clean match(es) the people disagree with (the most allowed is {max_wrong_clean}): {', '.join(w.line_id for w in wrong_clean[:10])}")
    if report.lines and report.clean / report.lines < min_clean_share:
        problems.append(f"{report.clean} of {report.lines} lines were settled cleanly, under the {min_clean_share:.0%} asked for")
    return problems


def render(report: YearReport, *, explain: bool = False, limit: int = 15) -> str:
    out = [f"{report.files} file(s), {report.statements} statement(s), {report.lines} line(s), {report.first} to {report.last}"]
    out += [f"  DOES NOT FOOT: {r}" for r in report.refusals] + [f"  gap: {g}" for g in report.gaps] + [f"  conflict: bank id {c} has other content in another file" for c in report.conflicts]
    if report.notes:
        out.append(f"  {report.notes} entr(ies) left out on purpose (a zero amount, not yet booked), each said in the statement's notes")
    counts = Counter(d.outcome for d in report.decisions)
    review = sum(d.needs_review for d in report.decisions)
    out.append("The rules: " + ", ".join(f"{counts[o]} {o.value}" for o in Outcome) + f"; {review} for a person to look at")
    if report.answered or report.unanswered != len(report.decisions):
        out.append(f"Compared with the people's answers ({report.answered} answered, {report.unanswered} lines with no answer, not scored):")
        share = f"{report.clean_agreed / report.clean:.1%}" if report.clean else "n/a"
        out.append(f"  clean matches (settled without asking anyone): {report.clean}, the people agree with {report.clean_agreed} ({share})  <- the accuracy that counts")
        out.append(f"  placed differently from the people: {len(report.wrong)} ({sum(w.clean for w in report.wrong)} of them clean); left to a person that the people placed: {len(report.missed)}")
        out += [f"  {name:<10} answered={r['lines']:<5} precision={r['precision']:.3f} recall={r['recall']:.3f}" for name, r in report.per_outcome.items()]
        for title, items in (("Placed differently", report.wrong), ("Left to a person, placed by the people", report.missed)):
            out += [f"{title} (first {min(limit, len(items))} of {len(items)}):"] if items else []
            for w in items[:limit]:
                line = f"  {w.line_id}: rules {w.rules.value} {';'.join(w.rules_invoices) or '-'}{' (clean)' if w.clean else ''}, people {w.people.value} {';'.join(w.people_invoices) or '-'}"
                out.append(line + (f" | {w.reason}" if explain else ""))
    return "\n".join(out)


# ---- inputs -----------------------------------------------------------------------------------------------------------------------------------------------------------------


def _rows(path: Path, required: Sequence[str]) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        names = [(h or "").strip().casefold() for h in reader.fieldnames or []]
        if missing := [r for r in required if r not in names]:
            raise InputError(f"{path.name} has no column for {', '.join(missing)} (columns found: {', '.join(names)})")
        return [{(k or "").strip().casefold(): (v or "").strip() for k, v in row.items()} for row in reader]


def read_invoices(path: Path) -> list[Invoice]:
    """The invoices the way `make finance-invoices` reads them (one reader, so the year is scored on what the ledger would hold), but a row it cannot read stops the run: a year scored with a
    bill missing would be scored wrong."""
    try:
        read = read_invoice_file(path.name, path.read_bytes(), InvoiceOptions())
    except LedgerFileError as exc:
        raise InputError(str(exc)) from None
    if read.unread:
        row, why = read.unread[0]
        raise InputError(f"{path.name} row {row}: {why}")
    return list(read.invoices)


def read_vendors(path: Path) -> dict[str, list[str]]:
    try:
        return read_vendor_file(path.name, path.read_bytes())
    except LedgerFileError as exc:
        raise InputError(str(exc)) from None


def read_answers(path: Path) -> Truth:
    answers: Truth = {}
    for n, row in enumerate(_rows(path, ("line_id", "outcome")), start=2):
        try:
            answers[row["line_id"]] = (Outcome(row["outcome"].casefold()), tuple(i.strip() for i in row.get("invoices", "").split(";") if i.strip()))
        except ValueError:
            raise InputError(f"{path.name} row {n}: outcome {row['outcome']!r} is not matched, partial, duplicate or unmatched") from None
    return answers


def write_answers(path: Path, decisions: Sequence[Decision]) -> None:
    """What the rules decided, as the answers file a person corrects: ids and outcomes only."""
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["line_id", "outcome", "invoices"])
        writer.writerows([d.line_id, d.outcome.value, ";".join(d.invoice_ids)] for d in decisions)


# ---- the command ------------------------------------------------------------------------------------------------------------------------------------------------------------


def synthetic(seed: int) -> tuple[YearReport, Truth]:
    year = build_year(seed)
    accounts = {file_name: label for label, (_, file_name, _) in ACCOUNTS.items()}
    options = CsvOptions(fmt=CSV_PRESETS["us"], account="main", currency="USD", negative_is=Direction.OUT)
    truth = year.truth()
    return assess(statement_files(year), year.invoices, year.vendors, truth, accounts, options), truth


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--synthetic", action="store_true", help="a made-up year (a regression guard, not an accuracy claim)")
    p.add_argument("--seed", type=int, default=2026, help="with --synthetic")
    p.add_argument("--statements", nargs="+", type=Path, default=[], help="the year's statement files")
    p.add_argument("--invoices", type=Path, help="the ERP's invoices and credit notes (CSV)")
    p.add_argument("--vendors", type=Path, help="vendor, name (CSV)")
    p.add_argument("--answers", type=Path, help="what the team decided for each line (CSV): compares the rules with the people")
    p.add_argument("--write-answers", type=Path, help="write the rules' decisions as an answers file for a person to correct")
    p.add_argument("--explain", action="store_true", help="print the rules' reason for each disagreement (it names the bank's payee)")
    p.add_argument("--max-wrong-clean", type=int, default=0, help="the most clean matches the people may disagree with (default 0)")
    p.add_argument("--min-clean-share", type=float, default=0.0, help="the least share of lines the rules must settle cleanly, 0 to 1")
    add_file_arguments(p)
    args = p.parse_args(argv)
    try:
        if args.synthetic:
            report, _ = synthetic(args.seed)
        else:
            if not (args.statements and args.invoices and args.vendors):
                raise InputError("give --statements, --invoices and --vendors (or --synthetic)")
            files = [(path.name, path.read_bytes()) for path in args.statements]
            answers = read_answers(args.answers) if args.answers else None
            report = assess(files, read_invoices(args.invoices), read_vendors(args.vendors), answers, accounts_from(args.account), csv_options_from(args))
            if args.write_answers:
                write_answers(args.write_answers, report.decisions)
    except (InputError, StatementFileError) as exc:
        print(f"cannot read an input: {exc}")
        return 2
    print(render(report, explain=args.explain))
    problems = verdict(report, args.max_wrong_clean, args.min_clean_share)
    print("PASSED" if not problems else "FAILED: " + "; ".join(problems))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

