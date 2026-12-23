"""The one-year test (scripts/tools/finance_year.py): twelve statements per account in the formats banks send, joined end to end, and every line scored against an answer.

The made-up year is a regression guard at the scale of a year, not an accuracy claim; what these tests also prove is that the *measurement* works on the failures a real year has: a statement
that does not foot, a month that is missing, a person who disagrees with a settled match."""
import csv
from decimal import Decimal
from pathlib import Path

import pytest

from app.domains.finance.rules.reconciliation import Direction, InvoiceKind, Outcome
from app.domains.finance.rules.statement_files import (
    CSV_PRESETS,
    CsvOptions,
    StatementFileError,
)
from scripts.tools.finance_year import (
    InputError,
    assess,
    main,
    read_answers,
    read_invoices,
    read_vendors,
    render,
    synthetic,
    verdict,
    write_answers,
)
from scripts.tools.finance_year_data import ACCOUNTS, build_year, statement_files

ACCOUNT_NAMES = {file_name: label for label, (_, file_name, _) in ACCOUNTS.items()}
OPTIONS = CsvOptions(fmt=CSV_PRESETS["us"], account="main", currency="USD", negative_is=Direction.OUT)


@pytest.fixture(scope="module")
def year():
    return build_year()


def run(year, files=None, answers=None):
    return assess(files if files is not None else statement_files(year), year.invoices, year.vendors, year.truth() if answers is None else answers, ACCOUNT_NAMES, OPTIONS)


def test_a_year_of_statements_in_four_formats_is_read_footed_joined_and_scored(year):
    report, _ = synthetic(2026)

    assert (report.files, report.statements, report.lines) == (24, 24, 322)
    assert not report.refusals and not report.gaps and not report.conflicts  # every statement foots, and twelve join end to end for each account
    assert {Path(name).suffix for name, _ in statement_files(year)} == {".sta", ".csv", ".xml"}
    assert [d.outcome for d in report.decisions].count(Outcome.MATCHED) == 238
    assert (len(report.wrong), len(report.missed), report.clean, report.clean_agreed) == (0, 0, 167, 167)
    assert verdict(report, 0, 0.0) == []


def test_the_year_is_deterministic(year):
    assert synthetic(2026)[0].decisions == synthetic(2026)[0].decisions
    assert statement_files(build_year(2026)) == statement_files(build_year(2026))
    assert statement_files(build_year(7)) != statement_files(build_year(2026))


def test_a_line_dropped_from_a_statement_is_a_statement_that_does_not_foot_and_the_run_fails(year):
    files = statement_files(year)
    name, raw = next((n, r) for n, r in files if n == "2026-04-eur.xml")
    text = raw.decode()
    cut = text.index("<Ntry>")
    broken = text[:cut] + text[text.index("</Ntry>", cut) + len("</Ntry>") :]
    report = run(year, [(n, broken.encode() if n == name else r) for n, r in files])

    assert len(report.refusals) == 1 and "eur ending 2026-04-30" in report.refusals[0]
    assert any("a statement does not foot" in problem for problem in verdict(report, 0, 0.0))


def test_a_missing_month_is_a_gap_between_the_statements_either_side(year):
    files = [(n, r) for n, r in statement_files(year) if n != "2026-05-eur.xml"]
    report = run(year, files)

    [gap] = report.gaps
    assert "'eur' (EUR)" in gap and "ending 2026-04-30" in gap and "ending 2026-06-30" in gap


def test_a_person_who_disagrees_with_a_clean_match_fails_the_run(year):
    clean_line = next(d for d in synthetic(2026)[0].decisions if d.outcome is Outcome.MATCHED and not d.needs_review)
    answers = {**year.truth(), clean_line.line_id: (Outcome.MATCHED, ("ERP-1",) if clean_line.invoice_ids != ("ERP-1",) else ("ERP-2",))}
    report = run(year, answers=answers)

    assert [w.line_id for w in report.wrong] == [clean_line.line_id] and report.wrong[0].clean
    assert report.clean_agreed == report.clean - 1
    assert "1 clean match(es) the people disagree with" in verdict(report, 0, 0.0)[0]
    assert verdict(report, 1, 0.0) == []  # a team that accepts one says so


def test_a_line_the_rules_leave_that_the_people_placed_is_a_miss_not_a_wrong_payment(year):
    unmatched = next(d for d in synthetic(2026)[0].decisions if d.outcome is Outcome.UNMATCHED and not d.invoice_ids)
    answers = {**year.truth(), unmatched.line_id: (Outcome.MATCHED, ("ERP-1",))}
    report = run(year, answers=answers)

    assert [m.line_id for m in report.missed] == [unmatched.line_id] and not report.wrong
    assert verdict(report, 0, 0.0) == []


def test_lines_with_no_answer_are_counted_and_not_scored(year):
    partial = {k: v for k, v in year.truth().items() if not k.startswith("eur:")}
    report = run(year, answers=partial)

    assert report.answered == len(partial) and report.unanswered == report.lines - len(partial)
    assert report.per_outcome["matched"]["lines"] == sum(1 for o, _ in partial.values() if o is Outcome.MATCHED)


def test_the_same_statement_in_two_files_is_one_set_of_lines(year):
    files = statement_files(year)
    report = run(year, files + [(f"again-{n}", r) for n, r in files[:2]])

    assert report.lines == 322 and not report.conflicts


def test_the_report_prints_ids_and_outcomes_and_no_payee_unless_asked(year):
    answers = {**year.truth(), "M000001": (Outcome.UNMATCHED, ())}
    text = render(run(year, answers=answers))

    assert "M000001: rules matched" in text and "ACME" not in text and "INV-2026" not in text
    assert "in the memo" not in text and "in the memo" in render(run(year, answers=answers), explain=True)  # the rules' reason is what `--explain` adds


# ---- the files a team supplies ----------------------------------------------------------------------------------------------------------------------------------------------


def invoices_csv(path: Path, year) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "vendor", "number", "amount", "currency", "kind"])
        writer.writerows([i.id, i.vendor, i.number, f"{i.amount:,.2f}", i.currency, i.kind.value] for i in year.invoices)


def vendors_csv(path: Path, year) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["vendor", "name"])
        writer.writerows([vendor, name] for vendor, names in year.vendors.items() for name in names)


def test_a_real_looking_run_from_files_on_disk_writes_the_answers_for_a_person_and_scores_them(year, tmp_path, capsys):
    files = []
    for name, raw in statement_files(year):
        (tmp_path / name).write_bytes(raw)
        files.append(str(tmp_path / name))
    invoices_csv(tmp_path / "invoices.csv", year)
    vendors_csv(tmp_path / "vendors.csv", year)
    common = ["--statements", *files, "--invoices", str(tmp_path / "invoices.csv"), "--vendors", str(tmp_path / "vendors.csv"), "--format", "us", "--currency", "USD", "--negative", "out"]
    accounts = [arg for pair in (("--account", f"{file_name}={label}") for file_name, label in ACCOUNT_NAMES.items()) for arg in pair]

    assert main([*common, *accounts, "--write-answers", str(tmp_path / "answers.csv")]) == 0  # no answers yet: the rules' own decisions, written for a person to correct
    assert "Compared with the people's answers" not in capsys.readouterr().out
    assert main([*common, *accounts, "--answers", str(tmp_path / "answers.csv")]) == 0  # the people agreed with all of it
    assert "the people agree with 167 (100.0%)" in capsys.readouterr().out


def test_the_answers_file_the_rules_write_reads_back_the_same(year, tmp_path):
    report = run(year)
    write_answers(tmp_path / "a.csv", report.decisions)
    answers = read_answers(tmp_path / "a.csv")

    assert answers == {d.line_id: (d.outcome, d.invoice_ids) for d in report.decisions}


def test_the_erp_export_is_read_with_kinds_and_refused_with_the_row(tmp_path):
    path = tmp_path / "inv.csv"
    path.write_text("id,vendor,number,amount,currency,kind,issued,due\nERP-1,acme,INV-1,\"1,234.50\",usd,Bill,2026-11-01,2026-12-01\nERP-2,acme,CN-1,10.00,USD,vendor credit,,\n", encoding="utf-8")
    first, second = read_invoices(path)

    assert (first.amount, first.currency, first.kind, str(first.due)) == (Decimal("1234.50"), "USD", InvoiceKind.INVOICE, "2026-12-01")
    assert second.kind is InvoiceKind.CREDIT_NOTE
    path.write_text("id,vendor,number,amount,currency\nERP-1,acme,INV-1,abc,USD\n", encoding="utf-8")
    with pytest.raises(InputError, match=r"inv\.csv row 2"):
        read_invoices(path)
    path.write_text("id,vendor,number,amount\nERP-1,acme,INV-1,1\n", encoding="utf-8")
    with pytest.raises(InputError, match="no currency column"):
        read_invoices(path)


def test_an_answer_that_is_not_an_outcome_is_refused_with_its_row(tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("line_id,outcome,invoices\nL1,matched,ERP-1;ERP-2\nL2,probably,\n", encoding="utf-8")

    with pytest.raises(InputError, match=r"a\.csv row 3: outcome 'probably'"):
        read_answers(path)
    path.write_text("line_id,outcome,invoices\nL1,matched,ERP-1;ERP-2\n", encoding="utf-8")
    assert read_answers(path) == {"L1": (Outcome.MATCHED, ("ERP-1", "ERP-2"))}


def test_vendors_are_one_row_per_name(tmp_path):
    path = tmp_path / "v.csv"
    path.write_text("vendor,name\nacme,Acme Corp\nacme,ACME CORP US\nglobex,Globex\n", encoding="utf-8")

    assert read_vendors(path) == {"acme": ["Acme Corp", "ACME CORP US"], "globex": ["Globex"]}


def test_the_command_exit_codes(tmp_path, capsys):
    assert main(["--synthetic"]) == 0
    assert "PASSED" in capsys.readouterr().out
    assert main(["--statements", str(tmp_path / "x.sta")]) == 2  # invoices and vendors are missing
    assert "give --statements, --invoices and --vendors" in capsys.readouterr().out


def test_a_file_that_is_not_a_statement_is_an_unreadable_input(year):
    with pytest.raises(StatementFileError):
        run(year, [("junk.txt", b"hello")])
