"""The payment-batch rules, one trap each. Pure: no store, no model, no clock."""
from datetime import date
from decimal import Decimal

import pytest

from app.domains.finance.rules.payment_screen import (
    BatchLine,
    Finding,
    Hold,
    KnownAccount,
    Status,
    aba_checksum_fails,
    batch_digest,
    iban_checksum_fails,
    normalize_account,
    screen_batch,
    us_account,
)
from app.domains.finance.rules.reconciliation import Invoice, VendorDirectory

VENDORS = VendorDirectory({"acme": ["Acme Corp", "ACME CORP US"], "globex": ["Globex GmbH", "GLOBEX GERMANY"]})
GOOD_IBAN = "DE89 3704 0044 0532 0130 00"
OTHER_IBAN = "GB82 WEST 1234 5698 7654 32"
DAY = date(2026, 11, 20)

INVOICES = [
    Invoice("ERP-1", "acme", "INV-0001", Decimal("1000.00"), "USD"),
    Invoice("ERP-2", "acme", "INV-0002", Decimal("500.00"), "USD"),
    Invoice("ERP-3", "globex", "INV-0003", Decimal("750.00"), "EUR"),
]
KNOWN = {"acme": [KnownAccount(normalize_account(GOOD_IBAN), DAY, None)], "globex": [KnownAccount(normalize_account(OTHER_IBAN), DAY, None)]}


def line(n=1, payee="Acme Corp", account=GOOD_IBAN, amount="1000.00", currency="USD", reference="INV-0001", invoice="") -> BatchLine:
    return BatchLine(n, payee, account, Decimal(amount), currency, reference, invoice)


def screen(*lines, unread=(), owed=None, holds=None, accounts=None):
    return screen_batch(list(lines), list(unread), VENDORS, INVOICES, owed or {}, holds or {}, KNOWN if accounts is None else accounts)


def findings(verdict, n=0):
    return {f for f, _ in verdict.lines[n].findings}


def test_a_line_that_pays_an_open_invoice_to_its_vendor_on_the_account_last_used_is_clean_and_the_batch_is_safe():
    verdict = screen(line(), line(2, amount="500.00", reference="INV-0002"))

    assert [v.status for v in verdict.lines] == [Status.CLEAN, Status.CLEAN]
    assert verdict.safe and verdict.lines[0].invoice_ids == ("ERP-1",) and verdict.lines[0].vendor == "acme"


def test_one_flagged_line_means_the_batch_is_not_safe_and_so_does_an_empty_one_or_an_unread_row():
    assert not screen(line(), line(2, payee="Nobody Ltd")).safe
    assert not screen().safe
    assert not screen(line(), unread=[("row 2", "amount is missing")]).safe


def test_a_held_invoice_is_blocked_with_the_hold_and_the_email_behind_it():
    verdict = screen(line(), holds={"ERP-1": Hold("bank_details_changed", "mail:VB-1")})

    assert findings(verdict) == {Finding.HELD} and verdict.lines[0].status is Status.BLOCKED
    assert "bank_details_changed, mail:VB-1" in verdict.lines[0].findings[0][1]


def test_an_invoice_already_settled_is_blocked_and_is_not_also_called_an_overpayment():
    verdict = screen(line(), owed={"ERP-1": ("settled", Decimal(0))})

    assert findings(verdict) == {Finding.ALREADY_PAID}


def test_a_payment_larger_than_what_is_still_owed_is_blocked_and_a_smaller_one_is_not():
    owed = {"ERP-1": ("partial", Decimal("400.00"))}

    assert findings(screen(line(amount="1000.00"), owed=owed)) == {Finding.OVER_OWED}
    assert screen(line(amount="400.00"), owed=owed).safe
    assert screen(line(amount="100.00"), owed=owed).safe  # a part-payment is a payment a person may mean


def test_a_payee_that_is_not_in_the_books_is_blocked_and_one_only_close_to_a_vendor_is_for_a_person():
    assert findings(screen(line(payee="Totally New Ltd"))) == {Finding.UNKNOWN_PAYEE}

    close = screen(line(payee="GLOBEX GERMNY", account=OTHER_IBAN, amount="750.00", currency="EUR", reference="INV-0003"))
    assert findings(close) == {Finding.PAYEE_NAME_CLOSE} and close.lines[0].status is Status.REVIEW


def test_an_invoice_that_belongs_to_another_vendor_is_blocked_by_name():
    verdict = screen(line(reference="INV-0003", amount="750.00", currency="USD"))

    assert verdict.lines[0].status is Status.BLOCKED
    assert Finding.UNKNOWN_INVOICE in findings(verdict) or Finding.NOT_THIS_VENDORS in findings(verdict)


def test_the_payee_of_one_vendor_naming_the_invoice_of_another_is_not_that_vendors_invoice():
    verdict = screen(line(payee="Globex GmbH", account=OTHER_IBAN, amount="1000.00", currency="USD", reference="INV-0001"))

    assert Finding.NOT_THIS_VENDORS in findings(verdict) or Finding.UNKNOWN_INVOICE in findings(verdict)


def test_a_line_that_names_no_invoice_is_for_a_person_not_clean():
    verdict = screen(line(reference="thanks for the work"))

    assert findings(verdict) == {Finding.NO_INVOICE} and verdict.lines[0].status is Status.REVIEW


def test_the_invoice_column_is_read_before_the_reference_text():
    verdict = screen(line(reference="monthly", invoice="INV-0002", amount="500.00"))

    assert verdict.safe and verdict.lines[0].invoice_ids == ("ERP-2",)


def test_an_account_that_differs_from_the_last_one_paid_is_blocked_with_what_to_do():
    verdict = screen(line(account=OTHER_IBAN))

    assert findings(verdict) == {Finding.ACCOUNT_CHANGED}
    assert "confirm the change by phone on the number already on file" in verdict.lines[0].findings[0][1]


def test_two_writings_of_the_same_account_are_one_account():
    assert screen(line(account=GOOD_IBAN.replace(" ", "").lower())).safe
    assert screen(line(account=GOOD_IBAN.replace(" ", "-"))).safe


def test_a_vendor_with_no_account_on_file_is_for_a_person_the_first_time():
    verdict = screen(line(), accounts={})

    assert findings(verdict) == {Finding.ACCOUNT_NOT_ON_FILE} and verdict.lines[0].status is Status.REVIEW


def test_an_older_account_of_the_vendor_is_for_a_person_and_a_newly_verified_one_is_the_current_one():
    older = [KnownAccount(normalize_account(GOOD_IBAN), date(2026, 1, 5), None), KnownAccount(normalize_account(OTHER_IBAN), date(2026, 6, 1), None)]
    assert findings(screen(line(), accounts={"acme": older})) == {Finding.ACCOUNT_USED_BEFORE}

    verified = [KnownAccount(normalize_account(GOOD_IBAN), date(2026, 1, 5), None), KnownAccount(normalize_account(OTHER_IBAN), None, date(2026, 11, 18))]
    assert screen(line(account=OTHER_IBAN), accounts={"acme": verified}).safe
    assert findings(screen(line(), accounts={"acme": verified})) == {Finding.ACCOUNT_USED_BEFORE}


@pytest.mark.parametrize(("account", "fails"), [(GOOD_IBAN, False), (OTHER_IBAN, False), ("DE89 3704 0044 0532 0130 01", True), ("1234567890", False), ("", False)])
def test_an_iban_with_wrong_check_digits_is_caught_and_other_accounts_are_not_judged(account, fails):
    assert iban_checksum_fails(account) is fails


def test_a_mistyped_iban_is_blocked_even_before_it_is_compared_with_the_account_on_file():
    verdict = screen(line(account="DE89 3704 0044 0532 0130 01"))

    assert Finding.BAD_ACCOUNT in findings(verdict) and Finding.ACCOUNT_CHANGED in findings(verdict)


@pytest.mark.parametrize(
    ("account", "read", "fails"),
    [
        ("011401533:000123456789", ("011401533", "000123456789"), False),
        ("011 401 533 : 0001-2345-6789", ("011401533", "000123456789"), False),  # spaces and hyphens a person adds for reading are not part of it
        ("011401534:000123456789", None, True),  # a digit of the routing number changed
        ("011401533", None, False),  # no colon: not said to be a US account
        ("011401533:", None, False),
        ("DE89370400440532013000", None, False),
        ("", None, False),
    ],
)
def test_a_us_account_is_a_routing_number_whose_check_digit_holds_and_an_account_and_a_mistyped_one_is_caught(account, read, fails):
    assert us_account(account) == read
    assert aba_checksum_fails(account) is fails


def test_a_mistyped_routing_number_is_blocked_like_a_mistyped_iban():
    known = {"acme": [KnownAccount("011401534:000123456789", DAY, None)]}  # on file as typed, so only the check digit can stop it

    verdict = screen(line(account="011401534:000123456789"), accounts=known)

    assert Finding.BAD_ACCOUNT in findings(verdict) and not verdict.safe
    assert "routing number's check digit" in " ".join(text for _, text in verdict.lines[0].findings)
    assert screen(line(account="011401533:000123456789"), accounts={"acme": [KnownAccount("011401533:000123456789", DAY, None)]}).safe


def test_the_same_invoice_twice_in_one_batch_is_blocked_on_the_second_line():
    verdict = screen(line(), line(2))

    assert verdict.lines[0].status is Status.CLEAN and findings(verdict, 1) == {Finding.TWICE_IN_BATCH}
    assert "also paid by line 1" in verdict.lines[1].findings[0][1]


def test_the_same_payment_with_no_invoice_twice_is_a_repeat_and_two_different_ones_are_not():
    repeat = screen(line(reference="retainer"), line(2, reference="retainer"))
    assert Finding.TWICE_IN_BATCH in findings(repeat, 1)

    different = screen(line(reference="retainer"), line(2, reference="retainer", amount="999.00"))
    assert Finding.TWICE_IN_BATCH not in findings(different, 1)


def test_a_payment_naming_several_invoices_is_checked_against_each_and_their_sum():
    verdict = screen(line(amount="1500.00", reference="INV-0001 AND INV-0002"))
    assert verdict.safe and verdict.lines[0].invoice_ids == ("ERP-1", "ERP-2")

    over = screen(line(amount="1600.00", reference="INV-0001 AND INV-0002"))
    assert findings(over) == {Finding.OVER_OWED}

    held = screen(line(amount="1500.00", reference="INV-0001 AND INV-0002"), holds={"ERP-2": Hold("likely_duplicate", None)})
    assert findings(held) == {Finding.HELD}


def test_an_invoice_in_another_currency_than_the_payment_is_not_found():
    verdict = screen(line(currency="EUR"))

    assert Finding.UNKNOWN_INVOICE in findings(verdict) and not verdict.safe


def test_the_digest_covers_exactly_what_the_batch_asks_the_bank_to_do():
    a = [line(), line(2, amount="500.00", reference="INV-0002")]

    assert batch_digest(a) == batch_digest(list(a))
    assert batch_digest(a) == batch_digest([line(account=GOOD_IBAN.replace(" ", "")), a[1]]), "an account written another way is the same instruction"
    assert batch_digest(a) != batch_digest([line(amount="1000.01"), a[1]])
    assert batch_digest(a) != batch_digest([a[1], a[0]]), "the order is part of the file"
    assert len(batch_digest(a)) == 12


TWINS = [Invoice("ERP-14", "acme", "INV-0114", Decimal("1180.00"), "USD"), Invoice("ERP-15", "acme", "114", Decimal("1180.00"), "USD")]


def test_a_line_that_carries_the_erps_id_is_the_invoice_with_that_id_even_when_two_bills_share_a_number():
    """The payment run built lines that named an invoice by its number, and the seeded month has the same bill entered twice (`INV-0114` and `114`): the line for the held copy was taken for the
    original, which is not held, and went into the bank file. A line from the run now carries the ERP's id and the screen uses it."""
    holds = {"ERP-15": Hold("likely_duplicate", None)}
    by_number = BatchLine(1, "Acme Corp", GOOD_IBAN, Decimal("1180.00"), "USD", "114", "114")
    by_id = BatchLine(1, "Acme Corp", GOOD_IBAN, Decimal("1180.00"), "USD", "114", "114", "ERP-15")

    taken_for_the_other = screen_batch([by_number], [], VENDORS, TWINS, {}, holds, KNOWN)
    named = screen_batch([by_id], [], VENDORS, TWINS, {}, holds, KNOWN)

    assert Finding.HELD not in {f for f, _ in taken_for_the_other.lines[0].findings}, "by number alone the held copy cannot be told from the original: that is the flaw"
    assert named.lines[0].invoice_ids == ("ERP-15",) and Finding.HELD in {f for f, _ in named.lines[0].findings} and named.lines[0].status is Status.BLOCKED


def test_an_id_the_books_do_not_have_or_that_belongs_to_another_vendor_is_flagged_not_trusted():
    unknown = screen_batch([BatchLine(1, "Acme Corp", GOOD_IBAN, Decimal("5.00"), "USD", "x", "x", "ERP-404")], [], VENDORS, TWINS, {}, {}, KNOWN)
    other = screen_batch([BatchLine(1, "Globex GmbH", OTHER_IBAN, Decimal("1180.00"), "USD", "114", "114", "ERP-15")], [], VENDORS, TWINS, {}, {}, KNOWN)

    assert Finding.UNKNOWN_INVOICE in {f for f, _ in unknown.lines[0].findings} and not unknown.safe
    assert Finding.NOT_THIS_VENDORS in {f for f, _ in other.lines[0].findings} and not other.safe
