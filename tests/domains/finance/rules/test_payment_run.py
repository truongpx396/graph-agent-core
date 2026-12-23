"""The payment run's pure half (app/domains/finance/rules/payment_run.py, docs/TOOL_PATTERNS.md 198): which invoices are asked for, which become payments, which the screen lets through, and the file.

No store and no clock. The file is held against the batch reader the screen already uses: what is written here must read back as the same payments, or the screen and the run would disagree about what a
file says."""
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.domains.finance.rules.payment_files import parse_batch
from app.domains.finance.rules.payment_run import (
    LeftOut,
    PayerAccount,
    RunLine,
    candidates,
    choose_format,
    current_account,
    lines_to_screen,
    next_banking_day,
    parse_payer_accounts,
    render_pain001,
    run_id,
    split,
    totals,
)
from app.domains.finance.rules.payment_screen import (
    BatchLine,
    BatchVerdict,
    Finding,
    KnownAccount,
    LineVerdict,
    Status,
)
from app.domains.finance.rules.reconciliation import Invoice, InvoiceKind

NS = {"p": "urn:iso:std:iso:20022:tech:xsd:pain.001.001.03"}
DE = "DE89370400440532013000"
GB = "GB82WEST12345698765432"
NOW = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)
DAY = date(2026, 12, 15)
PAYERS = {"EUR": PayerAccount(DE, "COBADEFFXXX"), "USD": PayerAccount(GB, None)}


def inv(i: int, vendor="acme", amount="100.00", currency="USD", due: date | None = None, kind=InvoiceKind.INVOICE) -> Invoice:
    return Invoice(f"ERP-{i}", vendor, f"INV-{i:04d}", Decimal(amount), currency, kind, None, due)


OPEN = ("open", Decimal("100.00"))


@pytest.mark.parametrize("raw", ["EUR=DE89 3704 0044 0532 0130 00", "eur=de89370400440532013000:cobadeffxxx", "EUR=DE89370400440532013000, USD=GB82WEST12345698765432"])
def test_paying_accounts_are_read_with_their_check_digits_and_an_optional_bic(raw):
    accounts = parse_payer_accounts(raw)

    assert accounts["EUR"].iban == DE and ("USD" in accounts) == ("USD=" in raw)
    assert accounts["EUR"].bic == ("COBADEFFXXX" if ":" in raw else None)


@pytest.mark.parametrize("raw", ["EUR=DE89370400440532013001", "XXX=DE89370400440532013000", "DE89370400440532013000", "EUR=", "EUR=DE89370400440532013000:no"])
def test_a_paying_account_that_is_not_an_iban_with_correct_check_digits_or_has_a_bad_bic_is_refused_and_the_message_does_not_print_it(raw):
    with pytest.raises(ValueError, match="FINANCE_PAYER_ACCOUNTS") as refused:
        parse_payer_accounts(raw)

    assert "0044" not in str(refused.value) and "3704" not in str(refused.value)


def test_an_empty_setting_names_no_account():
    assert parse_payer_accounts("  ") == {}


# --- which invoices -------------------------------------------------------------------------------------------------------


def test_invoices_asked_for_by_id_are_chosen_and_the_ones_a_run_must_not_pay_are_left_out_with_the_reason():
    invoices = [inv(1), inv(2), inv(3, kind=InvoiceKind.CREDIT_NOTE), inv(4)]
    owed = {"ERP-1": OPEN, "ERP-2": ("settled", Decimal(0)), "ERP-3": OPEN, "ERP-4": OPEN}

    chosen, left = candidates(invoices, owed, ids=["ERP-1", "ERP-2", "ERP-3", "ERP-4", "ERP-99"], due_by=None, in_flight={"ERP-4": "abc123abc123"})

    assert [i.id for i in chosen] == ["ERP-1"]
    why = {x.invoice_id: x.why for x in left}
    assert "already settled" in why["ERP-2"] and "credit note" in why["ERP-3"] and "already in payment run abc123abc123" in why["ERP-4"] and "no such invoice" in why["ERP-99"]


def test_a_due_date_asks_for_every_open_bill_due_by_then_oldest_first_and_says_nothing_of_the_ones_it_never_looked_at():
    invoices = [inv(1, due=date(2026, 12, 20)), inv(2, due=date(2026, 12, 10)), inv(3, due=None), inv(4, due=date(2026, 12, 1)), inv(5, due=date(2026, 12, 12), kind=InvoiceKind.CREDIT_NOTE)]
    owed = {"ERP-4": ("settled", Decimal(0))}

    chosen, left = candidates(invoices, owed, ids=[], due_by=date(2026, 12, 15), in_flight={})

    assert [i.id for i in chosen] == ["ERP-2"], "due by the 15th, open, not a credit note: ERP-4 is settled, ERP-1 is later, ERP-3 has no date"
    assert left == [], "an invoice a due date never selected is not 'left out': nobody asked for it"


def test_an_invoice_named_twice_is_chosen_once():
    chosen, _ = candidates([inv(1)], {"ERP-1": OPEN}, ids=["ERP-1", "ERP-1"], due_by=None, in_flight={})

    assert len(chosen) == 1


def test_the_current_account_is_the_one_most_recently_paid_or_confirmed_and_none_when_the_books_hold_none():
    old = KnownAccount(DE, date(2026, 1, 1), None)
    newer = KnownAccount(GB, None, date(2026, 11, 1))

    assert current_account([old, newer]) == newer and current_account([]) is None


# --- which lines ----------------------------------------------------------------------------------------------------------


def test_each_invoice_becomes_a_payment_at_what_is_still_owed_to_the_vendors_account_and_the_ones_that_cannot_are_left_out():
    invoices = [inv(1, amount="100.00"), inv(2, vendor="globex"), inv(3, currency="JPY", vendor="acme"), inv(4, vendor="acme", currency="EUR")]
    owed = {"ERP-1": ("partial", Decimal("40.00")), "ERP-2": OPEN, "ERP-3": OPEN, "ERP-4": OPEN}
    accounts = {"acme": [KnownAccount(DE, date(2026, 10, 1), None)]}

    lines, for_line, left = lines_to_screen(invoices, owed, accounts, {"acme": "Acme Corp", "globex": "Globex LLC"}, PAYERS)

    assert [(ln.n, ln.payee, ln.account, ln.amount, ln.currency, ln.reference) for ln in lines] == [
        (1, "Acme Corp", DE, Decimal("40.00"), "USD", "INV-0001"),
        (2, "Acme Corp", DE, Decimal("100.00"), "EUR", "INV-0004"),
    ], "the part-paid invoice is paid what is left, not what it was"
    assert {n: i.id for n, i in for_line.items()} == {1: "ERP-1", 2: "ERP-4"}
    why = {x.invoice_id: x.why for x in left}
    assert "no account of globex is on file" in why["ERP-2"] and "no paying account is set up for JPY" in why["ERP-3"]


US = "011401533:000123456789"


def test_with_an_ach_origin_a_run_that_pays_us_dollars_is_a_nacha_file_that_holds_dollars_only_and_leaves_the_rest_out_with_the_reason():
    invoices = [inv(1), inv(2, currency="EUR"), inv(3)]
    owed = {"ERP-1": OPEN, "ERP-2": ("open", Decimal("55.00")), "ERP-3": OPEN}

    fmt, kept, left = choose_format(invoices, owed, ach=True)

    assert fmt == "nacha" and [i.id for i in kept] == ["ERP-1", "ERP-3"]
    assert [(x.invoice_id, x.amount, x.currency) for x in left] == [("ERP-2", Decimal("55.00"), "EUR")] and "NACHA file, which holds US dollars only" in left[0].why and "EUR payments in their own run" in left[0].why


def test_without_an_ach_origin_or_without_a_dollar_payment_the_run_is_the_sepa_file_and_nothing_is_left_out():
    invoices = [inv(1), inv(2, currency="EUR")]

    assert choose_format(invoices, {}, ach=False) == ("pain.001", invoices, [])
    assert choose_format(invoices[1:], {}, ach=True) == ("pain.001", invoices[1:], [])


@pytest.mark.parametrize(("day", "banking"), [(date(2026, 12, 14), date(2026, 12, 14)), (date(2026, 12, 18), date(2026, 12, 18)), (date(2026, 12, 19), date(2026, 12, 21)), (date(2026, 12, 20), date(2026, 12, 21))])
def test_a_weekend_effective_date_moves_to_the_monday_and_a_weekday_stays(day, banking):
    assert next_banking_day(day) == banking


def test_for_a_nacha_file_a_dollar_invoice_whose_account_is_not_a_us_routing_and_account_or_whose_amount_does_not_fit_is_left_out_with_the_reason():
    invoices = [inv(1), inv(2, vendor="globex"), inv(3, vendor="initech"), inv(4, amount="100000000.00")]
    owed = {"ERP-1": OPEN, "ERP-2": OPEN, "ERP-3": OPEN, "ERP-4": ("open", Decimal("100000000.00"))}
    accounts = {"acme": [KnownAccount(US, date(2026, 10, 1), None)], "globex": [KnownAccount(DE, date(2026, 10, 1), None)], "initech": [KnownAccount("011401534:123", date(2026, 10, 1), None)]}
    invoices[3] = inv(4, vendor="acme", amount="100000000.00")

    lines, _, left = lines_to_screen(invoices, owed, accounts, {}, {"USD"}, ach=True)

    assert [ln.account for ln in lines] == [US]
    why = {x.invoice_id: x.why for x in left}
    assert "not a US routing number and account" in why["ERP-2"] and "not a US routing number and account" in why["ERP-3"], "an IBAN and a routing number with a wrong check digit cannot go in a NACHA file"
    assert "more than one NACHA entry holds" in why["ERP-4"]


def test_without_ach_the_same_dollar_invoice_to_an_iban_is_still_a_line_for_the_sepa_file():
    accounts = {"globex": [KnownAccount(DE, date(2026, 10, 1), None)]}

    lines, _, left = lines_to_screen([inv(2, vendor="globex")], {"ERP-2": OPEN}, accounts, {}, PAYERS)

    assert [ln.account for ln in lines] == [DE] and left == []


def _verdict(lines: list[BatchLine], statuses: dict[int, Status], unread=()) -> BatchVerdict:
    findings = {Status.BLOCKED: ((Finding.HELD, "INV-0002 is on hold (bank_details_changed, mail:VB-1)"),), Status.REVIEW: ((Finding.ACCOUNT_NOT_ON_FILE, "no account is on file"),), Status.CLEAN: ()}
    return BatchVerdict(tuple(LineVerdict(ln.n, statuses[ln.n], findings[statuses[ln.n]], None, ()) for ln in lines), tuple(unread), "d")


def test_only_the_clean_lines_are_written_renumbered_with_an_end_to_end_id_and_the_others_are_left_out_with_the_screens_own_words():
    invoices = [inv(1), inv(2), inv(3)]
    lines = [BatchLine(n, "Acme Corp", DE, Decimal("100.00"), "USD", f"INV-000{n}", f"INV-000{n}") for n in (1, 2, 3)]
    for_line = dict(zip((1, 2, 3), invoices, strict=True))

    clean, left = split(for_line, lines, _verdict(lines, {1: Status.CLEAN, 2: Status.BLOCKED, 3: Status.REVIEW}), DAY)

    assert [(c.n, c.invoice_id) for c in clean] == [(1, "ERP-1")] and clean[0].end_to_end_id == f"{run_id(clean, DAY)}-001"
    assert [(x.invoice_id, "on hold" in x.why) for x in left if x.invoice_id == "ERP-2"] == [("ERP-2", True)]
    assert {x.invoice_id for x in left} == {"ERP-2", "ERP-3"}


def test_a_row_the_screen_could_not_read_stops_the_whole_run_because_a_payment_nobody_screened_is_not_sent():
    lines = [BatchLine(1, "Acme Corp", DE, Decimal("100.00"), "USD", "INV-0001", "INV-0001")]

    clean, left = split({1: inv(1)}, lines, _verdict(lines, {1: Status.CLEAN}, unread=[("row 2", "no amount")]), DAY)

    assert clean == [] and [x.invoice_id for x in left] == ["ERP-1"]


def test_a_run_is_named_by_exactly_its_payments_and_its_day_whatever_the_order():
    a = RunLine(1, "ERP-1", "INV-0001", "acme", "Acme", DE, Decimal("100.00"), "USD", "")
    b = RunLine(2, "ERP-2", "INV-0002", "acme", "Acme", DE, Decimal("5.00"), "USD", "")

    assert run_id([a, b], DAY) == run_id([b, a], DAY) and len(run_id([a], DAY)) == 12
    assert run_id([a, b], DAY) != run_id([a], DAY) != run_id([RunLine(1, "ERP-1", "INV-0001", "acme", "Acme", GB, Decimal("100.00"), "USD", "")], DAY)
    assert run_id([a], DAY) != run_id([a], date(2026, 12, 16)), "the same invoices for another day are another instruction to the bank"


def test_totals_are_per_currency_and_never_added_across():
    lines = [RunLine(1, "a", "a", "v", "p", DE, Decimal("100.10"), "EUR", ""), RunLine(2, "b", "b", "v", "p", DE, Decimal("0.20"), "EUR", ""), RunLine(3, "c", "c", "v", "p", GB, Decimal("7"), "USD", "")]

    assert totals(lines) == {"EUR": Decimal("100.30"), "USD": Decimal("7")}


# --- the file -------------------------------------------------------------------------------------------------------------


def _lines() -> list[RunLine]:
    raw = [
        RunLine(1, "ERP-1", "INV-0001", "acme", "Acme & Sons <GmbH>", DE, Decimal("100.5"), "EUR", ""),
        RunLine(2, "ERP-2", "INV-0002", "acme", "Globex LLC", GB, Decimal("2000"), "USD", ""),
        RunLine(3, "ERP-3", "INV-0003", "acme", "Yen Co", DE, Decimal("5000"), "JPY", ""),
    ]
    run = run_id(raw, DAY)
    return [RunLine(r.n, r.invoice_id, r.invoice_number, r.vendor, r.payee, r.account, r.amount, r.currency, f"{run}-{r.n:03d}") for r in raw]


def test_the_file_is_one_block_per_currency_debiting_that_currencys_account_with_sepa_only_on_euros_and_each_currencys_own_decimals():
    payers = {**PAYERS, "JPY": PayerAccount("FR1420041010050500013M02606", None)}

    root = ET.fromstring(render_pain001(_lines(), payer_name="Northbridge for Ecorp", payers=payers, created=NOW, execute_on=date(2026, 12, 15)))

    blocks = root.findall("p:CstmrCdtTrfInitn/p:PmtInf", NS)
    assert [b.find("p:PmtInfId", NS).text.rsplit("-", 1)[1] for b in blocks] == ["EUR", "JPY", "USD"]
    by_ccy = {b.find("p:PmtInfId", NS).text.rsplit("-", 1)[1]: b for b in blocks}
    assert [b.find("p:DbtrAcct/p:Id/p:IBAN", NS).text for b in (by_ccy["EUR"], by_ccy["USD"])] == [DE, GB]
    assert by_ccy["EUR"].find("p:PmtTpInf/p:SvcLvl/p:Cd", NS).text == "SEPA" and by_ccy["USD"].find("p:PmtTpInf", NS) is None
    assert by_ccy["EUR"].find("p:DbtrAgt/p:FinInstnId/p:BIC", NS).text == "COBADEFFXXX" and by_ccy["USD"].find("p:DbtrAgt/p:FinInstnId/p:Othr/p:Id", NS).text == "NOTPROVIDED"
    amounts = {t.find("p:Amt/p:InstdAmt", NS).get("Ccy"): t.find("p:Amt/p:InstdAmt", NS).text for t in root.iter(f"{{{NS['p']}}}CdtTrfTxInf")}
    assert amounts == {"EUR": "100.50", "USD": "2000.00", "JPY": "5000"}
    assert root.find("p:CstmrCdtTrfInitn/p:GrpHdr/p:NbOfTxs", NS).text == "3" and by_ccy["EUR"].find("p:CtrlSum", NS).text == "100.50"


def test_a_name_with_markup_is_escaped_and_the_file_reads_back_as_the_same_payments_through_the_batch_reader():
    xml = render_pain001(_lines()[:2], payer_name="Payer", payers=PAYERS, created=NOW, execute_on=date(2026, 12, 15))

    assert "&lt;GmbH&gt;" in xml and "<GmbH>" not in xml
    lines, unread = parse_batch("run.xml", xml.encode())
    assert unread == [] and [(ln.payee, ln.account, ln.amount, ln.currency, ln.reference) for ln in lines] == [
        ("Acme & Sons <GmbH>", DE, Decimal("100.50"), "EUR", f"INV-0001 {_lines()[0].end_to_end_id}"),
        ("Globex LLC", GB, Decimal("2000.00"), "USD", f"INV-0002 {_lines()[1].end_to_end_id}"),
    ], "the remittance text is the invoice and the run's own reference: what a statement keeps, so the bank's line can be traced back"


def test_a_payment_file_with_no_payment_is_not_written_and_a_currency_with_no_paying_account_is_a_bug_not_a_case():
    with pytest.raises(ValueError, match="no payment"):
        render_pain001([], payer_name="P", payers=PAYERS, created=NOW, execute_on=date(2026, 12, 15))
    with pytest.raises(ValueError, match="no paying account for JPY"):
        render_pain001(_lines(), payer_name="P", payers=PAYERS, created=NOW, execute_on=date(2026, 12, 15))


def test_left_out_carries_what_a_person_needs_to_see_why():
    x = LeftOut("ERP-1", "INV-0001", "acme", Decimal("100.00"), "USD", "on hold")

    assert (x.invoice_number, x.why) == ("INV-0001", "on hold")


def test_a_character_xml_forbids_in_a_payees_name_is_dropped_so_the_file_still_parses_and_the_name_is_cut_to_what_the_schema_allows():
    """The escape used to come from the standard library's `xml` package, which does not drop them: one control character in a vendor's name made the whole bank file unreadable."""
    lines = [RunLine(1, "ERP-1", "INV-0001", "acme", "Acme\x00 &\x0b Sons \U0001f600 " + "x" * 200, DE, Decimal("100.00"), "EUR", "abc123abc123-001")]

    xml = render_pain001(lines, payer_name="Pay\x01er", payers=PAYERS, created=NOW, execute_on=DAY)

    root = ET.fromstring(xml)
    name = root.find("p:CstmrCdtTrfInitn/p:PmtInf/p:CdtTrfTxInf/p:Cdtr/p:Nm", NS).text
    assert name.startswith("Acme &amp; Sons".replace("&amp;", "&")) and "\x00" not in xml and "\x0b" not in xml and "\x01" not in xml and len(name) <= 70
    assert root.find("p:CstmrCdtTrfInitn/p:GrpHdr/p:InitgPty/p:Nm", NS).text == "Payer"

