"""The reconciliation core's rules, one trap each. Pure: no store, no model, no clock."""
from datetime import date
from decimal import Decimal

import pytest

from app.domains.finance.rules.reconciliation import (
    CURRENCY_EXPONENT,
    SECOND_PAYMENT_WINDOW_DAYS,
    SOURCE_FORMATS,
    BankLine,
    Invoice,
    InvoiceKind,
    Outcome,
    RowError,
    VendorDirectory,
    clean_bank_rows,
    find_duplicate_invoices,
    invoice_key,
    invoice_ref,
    memo_invoice_keys,
    memo_invoice_refs,
    normalize_name,
    parse_amount,
    parse_date,
    reconcile,
)

VENDORS = VendorDirectory({"acme": ["Acme Corp", "ACME CORPORATION LTD"], "globex": ["Globex Pte Ltd", "GLOBEX SINGAPORE"], "initech": ["Initech Inc"]})


def inv(n: int, vendor: str = "acme", amount: str = "100.00", currency: str = "USD", number: str | None = None) -> Invoice:
    return Invoice(f"ERP-{n}", vendor, number or f"INV-{n:04d}", Decimal(amount), currency)


def line(n: int, amount: str, memo: str, payer: str = "ACME CORP", day: int = 1, currency: str = "USD") -> BankLine:
    return BankLine(f"L{n}", date(2026, 11, day), Decimal(amount), currency, memo, payer)


def test_the_same_day_is_read_by_each_banks_own_format():
    # 03/04/2026 is 3 April for one bank and 4 March for another; the format is a per-source rule, never a guess.
    assert parse_date("03/04/2026", SOURCE_FORMATS["bank_b"]) == date(2026, 4, 3)
    assert parse_date("2026-04-03", SOURCE_FORMATS["bank_a"]) == date(2026, 4, 3)
    with pytest.raises(RowError):
        parse_date("2026-04-03", SOURCE_FORMATS["bank_b"])


@pytest.mark.parametrize(
    ("raw", "currency", "source", "expected"),
    [("1,240.50", "USD", "bank_a", "1240.50"), ("1.240,50", "USD", "bank_b", "1240.50"), ("12.000.000", "VND", "bank_b", "12000000")],
)
def test_amounts_are_read_with_the_banks_separators(raw, currency, source, expected):
    assert parse_amount(raw, currency, SOURCE_FORMATS[source]) == Decimal(expected)


@pytest.mark.parametrize(("raw", "currency"), [("", "USD"), ("abc", "USD"), ("1.50", "VND"), ("0.00", "USD"), ("5.00", "XXX"), ("5.000", "KWD")])
def test_an_amount_that_cannot_be_a_payment_is_refused_not_repaired(raw, currency):
    with pytest.raises(RowError):
        parse_amount(raw, currency, SOURCE_FORMATS["bank_a"])


def test_excluded_rows_are_counted_and_explained():
    rows = [
        {"id": "1", "date": "2026-11-02", "amount": "10.00", "currency": "USD", "memo": "x", "counterparty": "y"},
        {"id": "2", "date": "2026-11-02", "amount": "", "currency": "USD", "memo": "x", "counterparty": "y"},
    ]
    cleaned = clean_bank_rows("bank_a", rows)
    assert [ln.id for ln in cleaned.lines] == ["1"]
    assert cleaned.summary() == "bank_a: 1 of 2 rows excluded: 2 (amount is missing)"


def test_one_invoice_is_one_invoice_however_it_is_written():
    assert invoice_key("INV-0042") == invoice_key("42") == invoice_key("0042") == 42
    assert memo_invoice_keys("PMT ACME INV 42") == [42]
    assert memo_invoice_keys("Payment for invoice #0042") == [42]
    assert memo_invoice_keys("42") == [42]
    assert memo_invoice_keys("PMT ACME INV 00") == []  # a memo the bank cut short names nothing
    assert memo_invoice_keys("INV-0042 inv 42") == [42]
    assert memo_invoice_keys("INV-0042 INV-0043") == [42, 43]


def test_the_year_in_an_invoice_number_is_part_of_it_and_not_its_identity():
    # Reading the first run of digits made INV-2026-0114 and INV-2026-0115 both "invoice 2026".
    assert invoice_ref("INV-2026-0114") == (2026, 114) and invoice_key("INV-2026-0114") == 114
    assert invoice_ref("INV-0114") == invoice_ref("114") == (114,)
    assert invoice_ref("INV 00") == () and invoice_ref("no digits") == ()
    assert memo_invoice_refs("PMT INV 2026-0115") == [(2026, 115)]
    assert memo_invoice_refs("invoice #2026/0115") == [(2026, 115)]
    assert memo_invoice_refs("2026-0115") == [(2026, 115)]


def test_a_memo_that_lists_several_invoices_names_each_of_them():
    assert memo_invoice_refs("INV 114 AND 115") == [(114,), (115,)]
    assert memo_invoice_refs("invoices 114, 115 & 116") == [(114,), (115,), (116,)]
    assert memo_invoice_refs("INV-2026-0114 + INV-2026-0115") == [(2026, 114), (2026, 115)]
    assert memo_invoice_refs("PAID INV 114 THANKS") == [(114,)]


def test_two_invoices_of_one_year_are_two_invoices_and_each_payment_settles_its_own():
    invoices = [inv(1, number="INV-2026-0114", amount="1000.00"), inv(2, number="INV-2026-0115", amount="1000.00")]
    first, second = reconcile([line(1, "1000.00", "INV-2026-0114", day=3), line(2, "1000.00", "INV-2026-0115", day=9)], invoices, VENDORS)
    assert (first.outcome, first.invoice_ids) == (Outcome.MATCHED, ("ERP-1",))
    assert (second.outcome, second.invoice_ids) == (Outcome.MATCHED, ("ERP-2",))  # was "paid twice" with ERP-1 when both read as invoice 2026
    assert find_duplicate_invoices(invoices) == []


def test_a_memo_without_the_year_still_names_the_invoice_unless_it_fits_two():
    one = [inv(1, number="INV-2026-0114", amount="1000.00"), inv(2, number="INV-2026-0115", amount="900.00")]
    [d] = reconcile([line(1, "1000.00", "114")], one, VENDORS)
    assert (d.outcome, d.invoice_ids) == (Outcome.MATCHED, ("ERP-1",))
    two = [inv(1, number="INV-2025-0114", amount="1000.00"), inv(2, number="INV-2026-0114", amount="1000.00")]
    [short] = reconcile([line(1, "1000.00", "INV 114")], two, VENDORS)
    assert short.outcome is Outcome.UNMATCHED and "fits more than one" in short.reason
    [whole] = reconcile([line(1, "1000.00", "INV-2026-0114")], two, VENDORS)
    assert (whole.outcome, whole.invoice_ids) == (Outcome.MATCHED, ("ERP-2",))


def test_a_memo_with_more_parts_than_the_invoice_has_names_a_different_thing():
    # A memo that is a date, 2026-11-03, must not name invoice 3.
    [d] = reconcile([line(1, "100.00", "2026-11-03")], [inv(3, amount="100.00", number="3")], VENDORS)
    assert d.outcome is Outcome.UNMATCHED


def test_company_names_differ_only_in_legal_form():
    assert normalize_name("ACME CORPORATION LTD") == normalize_name("Acme Corp.") == "acme"


def test_a_name_is_taken_for_a_vendor_only_when_it_is_close_to_one():
    assert VENDORS.resolve("GLOBEX SNGAPORE") == ("globex", "fuzzy")
    assert VENDORS.resolve("Acme Corp SG") == ("acme", "alias")
    assert VENDORS.resolve("RANDOM TRADING LLC") is None


def test_a_vendor_named_in_a_description_is_found_only_when_it_is_the_only_one_named():
    assert VENDORS.find_in_text("ACH CREDIT ACME CORP INV-2026-0114") == ("acme", "in text")
    assert VENDORS.find_in_text("WIRE OUT INITECH INC") == ("initech", "in text")
    assert VENDORS.find_in_text("ACME CORP AND INITECH INC SHARED COSTS") is None  # two vendors: a person says which
    assert VENDORS.find_in_text("ACMEFOODS DELIVERY") is None  # whole words, not a piece of one
    assert VENDORS.find_in_text("") is None


def test_with_no_payee_column_the_description_names_the_vendor_and_a_person_still_looks():
    [d] = reconcile([line(1, "100.00", "ACH DEBIT ACME CORP INV-0001", payer="")], [inv(1)], VENDORS)
    assert (d.outcome, d.invoice_ids, d.needs_review) == (Outcome.MATCHED, ("ERP-1",), True)  # the vendor came from the text, not the table: never a clean match


def test_a_payee_that_is_given_but_unknown_is_not_looked_for_in_the_description():
    [d] = reconcile([line(1, "100.00", "ACME CORP INV-0001", payer="RANDOM TRADING LLC")], [inv(1)], VENDORS)
    assert d.outcome is Outcome.UNMATCHED


def test_a_description_that_names_one_vendor_and_an_invoice_of_another_is_not_a_match():
    [d] = reconcile([line(1, "100.00", "ACH DEBIT INITECH INC INV-0001", payer="")], [inv(1)], VENDORS)
    assert d.outcome is Outcome.UNMATCHED and "belongs to acme" in d.reason


def test_one_name_under_two_vendors_is_refused_at_load():
    with pytest.raises(ValueError, match="both"):
        VendorDirectory({"a": ["Acme Corp"], "b": ["ACME CORPORATION"]})


def test_exact_amount_and_number_is_a_clean_match():
    [d] = reconcile([line(1, "100.00", "INV-0001")], [inv(1)], VENDORS)
    assert (d.outcome, d.invoice_ids, d.needs_review) == (Outcome.MATCHED, ("ERP-1",), False)
    assert "invoice number 1 in the memo" in d.reason


def test_a_payment_from_another_vendor_is_not_matched_to_the_named_invoice():
    [d] = reconcile([line(1, "100.00", "INV-0001", payer="INITECH INC")], [inv(1, "acme")], VENDORS)
    assert d.outcome is Outcome.UNMATCHED
    assert "belongs to acme" in d.reason


def test_any_shortfall_is_a_part_payment_left_open_and_never_a_fee():
    # A payment out is debited by exactly what was sent, so a short one is not a bank fee: it is a discount, a credit, a short-pay or a mistake, and only a person knows.
    small, large = reconcile([line(1, "98.50", "INV-0001"), line(2, "40.00", "INV-0002")], [inv(1), inv(2)], VENDORS)
    assert (small.outcome, small.residual) == (Outcome.PARTIAL, Decimal("1.50"))
    assert (large.outcome, large.residual) == (Outcome.PARTIAL, Decimal("60.00"))
    assert small.needs_review and large.needs_review
    assert "discount" not in small.reason and "credit note" not in small.reason


def test_a_shortfall_the_size_of_a_common_discount_says_so_without_settling_anything():
    [d] = reconcile([line(1, "1960.00", "INV-0001")], [inv(1, amount="2000.00")], VENDORS)
    assert d.outcome is Outcome.PARTIAL and d.residual == Decimal("40.00")
    assert "2% of the invoice" in d.reason and "vendor's terms" in d.reason


def test_the_discount_hint_rounds_in_the_currencys_own_decimals_and_not_after_an_earlier_part_payment():
    [yen] = reconcile([line(1, "980000", "INV-0001", currency="JPY")], [inv(1, amount="1000000", currency="JPY")], VENDORS)
    assert "2% of the invoice" in yen.reason  # 20,000 yen, no decimals
    first, second = reconcile([line(1, "50.00", "INV-0001", day=1), line(2, "48.00", "INV-0001", day=2)], [inv(1)], VENDORS)
    assert "discount" not in second.reason  # 2.00 is 2% of 100.00, but the invoice was already part-paid: the shortfall is not a discount on the whole


def test_a_shortfall_equal_to_one_credit_note_of_the_vendor_names_it():
    note = Invoice("ERP-9", "acme", "CN-0009", Decimal("120.00"), "USD", InvoiceKind.CREDIT_NOTE)
    [d] = reconcile([line(1, "4380.00", "INV-0001")], [inv(1, amount="4500.00"), note], VENDORS)
    assert d.outcome is Outcome.PARTIAL and d.residual == Decimal("120.00")
    assert "credit note CN-0009 (ERP-9)" in d.reason and "a person applies the credit" in d.reason
    other = Invoice("ERP-9", "initech", "CN-0009", Decimal("120.00"), "USD", InvoiceKind.CREDIT_NOTE)  # another vendor's credit is not this vendor's
    [d2] = reconcile([line(1, "4380.00", "INV-0001")], [inv(1, amount="4500.00"), other], VENDORS)
    assert "credit note" not in d2.reason


def test_two_parts_settle_an_invoice_and_a_third_payment_is_a_duplicate():
    first, second, third = reconcile(
        [line(1, "60.00", "INV-0001", day=1), line(2, "40.00", "INV 1", day=2), line(3, "40.00", "1", day=3)], [inv(1)], VENDORS
    )
    assert [first.outcome, second.outcome, third.outcome] == [Outcome.PARTIAL, Outcome.MATCHED, Outcome.DUPLICATE]
    assert "completes it" in second.reason
    assert "already settled by L2" in third.reason


def test_a_second_payment_with_no_invoice_number_is_flagged_when_the_vendor_just_settled_one_of_that_amount():
    first, again = reconcile([line(1, "500.00", "INV-0001", day=3), line(2, "500.00", "PMT ACME", day=4)], [inv(1, amount="500.00")], VENDORS)
    assert first.outcome is Outcome.MATCHED
    assert (again.outcome, again.invoice_ids, again.needs_review) == (Outcome.DUPLICATE, ("ERP-1",), True)
    assert "possibly a second payment" in again.reason and "settled by L1 1 day(s) earlier" in again.reason


def test_the_second_payment_flag_has_a_window_an_open_invoice_to_take_it_and_needs_the_same_amount():
    late = 3 + SECOND_PAYMENT_WINDOW_DAYS + 1
    _, outside = reconcile([line(1, "500.00", "INV-0001", day=3), line(2, "500.00", "PMT ACME", day=late)], [inv(1, amount="500.00")], VENDORS)
    assert outside.outcome is Outcome.UNMATCHED
    _, taken = reconcile([line(1, "500.00", "INV-0001", day=3), line(2, "500.00", "PMT ACME", day=4)], [inv(1, amount="500.00"), inv(2, amount="500.00")], VENDORS)
    assert (taken.outcome, taken.invoice_ids) == (Outcome.MATCHED, ("ERP-2",))  # a monthly retainer is not a duplicate while there is an invoice open for it
    _, other = reconcile([line(1, "500.00", "INV-0001", day=3), line(2, "510.00", "PMT ACME", day=4)], [inv(1, amount="500.00")], VENDORS)
    assert other.outcome is Outcome.UNMATCHED


def test_without_an_invoice_number_only_a_single_open_invoice_of_that_amount_matches():
    [one] = reconcile([line(1, "100.00", "PMT ACME")], [inv(1)], VENDORS)
    assert (one.outcome, one.invoice_ids) == (Outcome.MATCHED, ("ERP-1",))
    [two] = reconcile([line(1, "100.00", "PMT ACME")], [inv(1), inv(2)], VENDORS)
    assert two.outcome is Outcome.UNMATCHED
    assert "2 open invoices of that amount" in two.reason


def test_a_fuzzy_vendor_name_matches_but_is_left_for_a_person_to_confirm():
    [d] = reconcile([line(1, "100.00", "INV-0001", payer="GLOBEX SNGAPORE")], [inv(1, "globex")], VENDORS)
    assert (d.outcome, d.needs_review) == (Outcome.MATCHED, True)


def test_a_payment_naming_several_invoices_settles_them_all_when_what_is_open_adds_up_exactly():
    [d] = reconcile([line(1, "300.00", "INV 1 AND 2, 3")], [inv(1), inv(2, amount="80.00"), inv(3, amount="120.00")], VENDORS)

    assert (d.outcome, d.invoice_ids, d.needs_review) == (Outcome.MATCHED, ("ERP-1", "ERP-2", "ERP-3"), False)
    assert "add" not in d.reason and "300.00 USD open on 3 invoices" in d.reason


def test_each_invoice_of_a_several_invoice_payment_is_settled_so_a_second_payment_of_it_is_seen():
    first, second = reconcile([line(1, "200.00", "INV-0001 INV-0002", day=1), line(2, "200.00", "INV-0001 INV-0002", day=3)], [inv(1), inv(2)], VENDORS)

    assert first.outcome is Outcome.MATCHED
    assert (second.outcome, second.invoice_ids) == (Outcome.DUPLICATE, ("ERP-1", "ERP-2"))
    assert "were already settled by L1" in second.reason


def test_a_payment_that_settled_one_of_the_named_invoices_before_is_left_for_a_person():
    pays_one, pays_both = reconcile([line(1, "100.00", "INV-0001", day=1), line(2, "200.00", "INV-0001 INV-0002", day=3)], [inv(1), inv(2)], VENDORS)

    assert pays_one.outcome is Outcome.MATCHED
    assert pays_both.outcome is Outcome.UNMATCHED and "INV-0001 was already settled by L1" in pays_both.reason


def test_an_earlier_part_payment_counts_against_what_is_open_on_a_named_invoice():
    first, second = reconcile([line(1, "40.00", "INV-0001", day=1), line(2, "160.00", "INV-0001 INV-0002", day=3)], [inv(1), inv(2)], VENDORS)

    assert first.outcome is Outcome.PARTIAL
    assert (second.outcome, second.invoice_ids) == (Outcome.MATCHED, ("ERP-1", "ERP-2"))  # 60.00 still open on the first and 100.00 on the second


@pytest.mark.parametrize(("paid", "difference"), [("290.00", "10.00 short"), ("310.00", "10.00 over")])
def test_several_invoices_that_do_not_add_up_are_never_split_by_a_guess(paid, difference):
    [d] = reconcile([line(1, paid, "INV-0001 INV-0002 INV-0003")], [inv(1), inv(2), inv(3)], VENDORS)

    assert d.outcome is Outcome.UNMATCHED and d.invoice_ids == ()
    assert f"add up to 300.00 USD, but {paid} was paid, {difference}" in d.reason


def test_a_shortfall_on_several_invoices_names_a_credit_note_of_the_same_size_and_never_applies_it():
    note = Invoice("ERP-9", "acme", "CN-0009", Decimal("10.00"), "USD", InvoiceKind.CREDIT_NOTE)

    [d] = reconcile([line(1, "190.00", "INV-0001 INV-0002")], [inv(1), inv(2), note], VENDORS)

    assert d.outcome is Outcome.UNMATCHED and "equals credit note CN-0009" in d.reason


@pytest.mark.parametrize(
    ("memo", "payer", "says"),
    [
        ("INV-0001 INV-0099", "ACME CORP", "for invoice 99 the payer is acme and there is no such invoice"),
        ("INV-0001 INV-0004", "ACME CORP", "for invoice 4 the payer is acme and it belongs to initech"),
        ("INV-0001 INV-0002", "SOMEONE ELSE LLC", "not a known vendor"),
        ("INV-0001 INV 1", "ACME CORP", ""),  # the same invoice twice is one name: it is the single-invoice rule
    ],
)
def test_a_named_invoice_that_is_not_the_payers_stops_the_whole_payment(memo, payer, says):
    [d] = reconcile([line(1, "100.00" if not says else "200.00", memo, payer=payer)], [inv(1), inv(2), inv(4, "initech")], VENDORS)

    if says:
        assert d.outcome is Outcome.UNMATCHED and says in d.reason
    else:
        assert d.invoice_ids == ("ERP-1",)


def test_one_invoice_named_two_ways_is_not_two_invoices():
    [d] = reconcile([line(1, "100.00", "INV-2026-0114 AND 114")], [inv(1, number="INV-2026-0114")], VENDORS)

    assert (d.outcome, d.invoice_ids) == (Outcome.MATCHED, ("ERP-1",))


def test_a_payment_with_no_invoice_number_that_equals_two_open_invoices_names_them_and_settles_nothing():
    [d] = reconcile([line(1, "180.00", "PMT ACME")], [inv(1, amount="100.00"), inv(2, amount="80.00"), inv(3, amount="500.00")], VENDORS)

    assert d.outcome is Outcome.UNMATCHED and d.invoice_ids == ()
    assert "equals what is open on INV-0001 and INV-0002 together: a person confirms and splits it" in d.reason


def test_two_sets_of_invoices_that_add_up_to_the_same_payment_are_not_guessed_between():
    [d] = reconcile([line(1, "180.00", "PMT ACME")], [inv(1, amount="100.00"), inv(2, amount="80.00"), inv(3, amount="90.00"), inv(4, amount="90.00")], VENDORS)

    assert d.outcome is Outcome.UNMATCHED and "together" not in d.reason


def test_a_several_invoice_payment_before_one_of_them_was_issued_is_flagged():
    late = Invoice("ERP-2", "acme", "INV-0002", Decimal("100.00"), "USD", issued=date(2026, 11, 20))

    [d] = reconcile([line(1, "200.00", "INV-0001 INV-0002", day=5)], [inv(1), late], VENDORS)

    assert (d.outcome, d.needs_review) == (Outcome.MATCHED, True) and "before INV-0002 was issued" in d.reason


def test_overpayment_is_never_applied():
    [d] = reconcile([line(1, "110.00", "INV-0001")], [inv(1)], VENDORS)
    assert d.outcome is Outcome.UNMATCHED
    assert "more than the 100.00 still open" in d.reason


def test_an_invoice_in_another_currency_is_not_the_one_named():
    [d] = reconcile([line(1, "100.00", "INV-0001", currency="SGD")], [inv(1, currency="USD")], VENDORS)
    assert d.outcome is Outcome.UNMATCHED


def test_the_same_bill_entered_twice_is_found_whatever_the_number_looks_like():
    twins = find_duplicate_invoices([inv(1, number="INV-0042"), inv(2, number="42"), inv(3, "initech", number="42"), inv(4, number="INV-0043")])
    assert [[i.id for i in g] for g in twins] == [["ERP-1", "ERP-2"]]


def test_decisions_come_in_posting_order_whatever_order_the_lines_arrive_in():
    decisions = reconcile([line(2, "40.00", "INV 1", day=2), line(1, "60.00", "INV-0001", day=1)], [inv(1)], VENDORS)
    assert [d.line_id for d in decisions] == ["L1", "L2"]


def test_every_currency_fits_the_two_decimals_the_ledger_stores():
    # fin_*.amount is NUMERIC(20, 2): a 3-decimal currency would be rounded by the database without a word.
    assert max(CURRENCY_EXPONENT.values()) <= 2


def test_a_euro_statement_loads_and_a_currency_the_module_does_not_list_is_excluded_and_reported():
    rows = [
        {"id": "E1", "date": "2026-11-02", "amount": "1,240.50", "currency": "EUR", "memo": "INV-0001", "counterparty": "ACME CORP"},
        {"id": "E2", "date": "2026-11-02", "amount": "5.000", "currency": "KWD", "memo": "INV-0002", "counterparty": "ACME CORP"},
    ]
    cleaned = clean_bank_rows("bank_a", rows)
    assert [ln.id for ln in cleaned.lines] == ["E1"]
    assert cleaned.lines[0].amount == Decimal("1240.50")
    assert cleaned.rejected == (("E2", "currency 'KWD' is not one this module knows"),)


def test_a_currency_with_no_decimals_refuses_a_fraction_and_one_with_cents_refuses_a_third_decimal():
    fmt = SOURCE_FORMATS["bank_a"]
    assert parse_amount("1,500", "JPY", fmt) == Decimal("1500")
    with pytest.raises(RowError, match="more decimals"):
        parse_amount("1500.50", "JPY", fmt)
    with pytest.raises(RowError, match="more decimals"):
        parse_amount("12.345", "EUR", fmt)


def test_a_part_payment_in_a_currency_the_table_does_not_list_is_still_a_part_payment_for_a_person():
    # A row that reached the ledger by a path that did not check its currency must not stop the whole period's reconciliation.
    [d] = reconcile([line(1, "99.00", "INV-0001", currency="XXX")], [inv(1, currency="XXX")], VENDORS)
    assert d.outcome is Outcome.PARTIAL
    assert d.needs_review
