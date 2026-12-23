"""The ERP's invoice and vendor files (`app/domains/finance/rules/ledger_files.py`, pattern 192): what each shape of export gives, and what is refused rather than guessed.

The fixtures in scenarios/ledger/ are invented in the shapes real exports take (a QuickBooks-style report with a title above its header, an Oracle Payables report with a line per row and no id);
the inline files are the single rule each test is about."""
from decimal import Decimal
from pathlib import Path

import pytest

from app.domains.finance.rules.ledger_files import (
    InvoiceOptions,
    LedgerFileError,
    merged_vendors,
    read_invoice_file,
    read_vendor_file,
    total_by_currency,
)
from app.domains.finance.rules.reconciliation import InvoiceKind, VendorDirectory
from app.domains.finance.rules.statement_files import CSV_PRESETS

FILES = Path(__file__).resolve().parents[4] / "scenarios" / "ledger"
US = InvoiceOptions(fmt=CSV_PRESETS["us"], currency="USD")


def read(text: str, options: InvoiceOptions | None = None, name: str = "bills.csv"):
    return read_invoice_file(name, text.encode(), options or InvoiceOptions(currency="USD"))


def test_a_report_with_a_title_above_its_header_gives_its_bills_and_says_what_it_left_out():
    f = read_invoice_file("bills-us.csv", (FILES / "bills-us.csv").read_bytes(), US)

    assert [i.id for i in f.invoices] == ["1001", "1002", "1003", "1004", "1007"]
    assert [i.kind for i in f.invoices] == [InvoiceKind.INVOICE] * 3 + [InvoiceKind.CREDIT_NOTE, InvoiceKind.INVOICE]
    assert f.invoices[0].amount == Decimal("1250.00") and str(f.invoices[0].due) == "2026-12-02"
    assert [n for n, _ in f.left_out] == [9, 10, 13]
    assert f.left_out[0][1].startswith("status 'Voided'") and f.left_out[1][1].startswith("type 'Bill Payment'") and f.left_out[2][1] == "a total line"
    assert [n for n, _ in f.unread] == [12] and "negative on a bill" in f.unread[0][1]
    assert any("1 bill(s) have no number" in note for note in f.notes)


def test_a_credit_note_is_one_because_its_type_says_so_whatever_its_sign():
    f = read("id,vendor,number,amount,kind\nA,acme,CN-1,(250.00),Vendor Credit\nB,acme,CN-2,250.00,credit note\nC,acme,CN-3,-250.00,Credit Memo\n")

    assert [(i.kind, i.amount) for i in f.invoices] == [(InvoiceKind.CREDIT_NOTE, Decimal("250.00"))] * 3


def test_a_negative_amount_on_a_bill_is_refused_never_read_as_a_credit_and_a_zero_is_no_invoice():
    f = read("id,vendor,number,amount,kind\nA,acme,INV-1,-75.00,Bill\nB,acme,INV-2,0.00,Bill\nC,acme,INV-3,75.00,Bill\n")

    assert [i.id for i in f.invoices] == ["C"]
    assert [(n, "sign never decides" in why or "zero" in why) for n, why in f.unread] == [(2, True), (3, True)]


def test_one_bill_on_several_rows_with_different_amounts_is_a_line_item_export_and_is_not_added_up():
    f = read("id,vendor,number,amount\nB1,acme,INV-1,10.00\nB1,acme,INV-1,15.00\nB2,acme,INV-2,5.00\nB1,acme,INV-1,20.00\n")

    assert [i.id for i in f.invoices] == ["B2"]
    assert [n for n, _ in f.unread] == [2, 3, 5] and all("line-item export" in why for _, why in f.unread)


def test_a_row_repeated_exactly_is_read_once_and_said_once_not_per_row():
    f = read_invoice_file("oracle.csv", (FILES / "bills-oracle-lines.csv").read_bytes(), InvoiceOptions(fmt=CSV_PRESETS["uk"], id_from_number=True))

    assert [(i.vendor, i.number, i.amount, i.kind) for i in f.invoices] == [
        ("Northside Books Ltd", "90011", Decimal("40.42"), InvoiceKind.INVOICE),
        ("Harbour Library Supply", "90012", Decimal("137.16"), InvoiceKind.INVOICE),
        ("Northside Books Ltd", "90013", Decimal("12.00"), InvoiceKind.CREDIT_NOTE),
    ]
    assert [n for n in f.notes if "repeat" in n] == ["2 row(s) repeat an earlier row exactly (a bill with several lines whose bill-level amount is repeated on each): read once"]
    assert {i.currency for i in f.invoices} == {"GBP"}


def test_a_file_with_no_id_of_the_erps_own_is_refused_unless_the_vendor_and_the_number_are_said_to_be_the_id():
    text = "vendor,number,amount\nacme,INV-1,10.00\nacme,,20.00\n"
    with pytest.raises(LedgerFileError, match="no id column"):
        read(text)

    f = read(text, InvoiceOptions(currency="USD", id_from_number=True))
    assert [i.id for i in f.invoices] == ["acme/INV-1"]
    assert f.unread == ((3, "no number to make an id from"),)


def test_a_file_that_does_not_say_its_currency_needs_it_said_and_the_note_follows():
    text = "id,vendor,number,amount\nA,acme,INV-1,10.00\n"
    with pytest.raises(LedgerFileError, match="no currency column"):
        read_invoice_file("b.csv", text.encode())

    assert "every amount is read as USD" in read(text).notes[0]


def test_an_open_balance_is_not_an_amount_and_the_message_says_why():
    with pytest.raises(LedgerFileError, match="an open balance is not an amount"):
        read("id,vendor,number,open balance\nA,acme,INV-1,10.00\n")


def test_a_bill_exported_as_lines_has_no_amount_column_to_read():
    with pytest.raises(LedgerFileError, match="no header with a column for"):
        read("Bill no.,Supplier,Bill Date,Due Date,Account,Line Amount\nINV-1,acme,2026-11-01,2026-12-01,Supplies,10.00\n")


def test_a_type_that_is_neither_a_bill_nor_a_payment_is_refused_for_a_person_to_say():
    f = read("id,vendor,number,amount,kind\nA,acme,P-1,10.00,Prepayment\nB,acme,INV-1,10.00,Standard\n")

    assert [i.id for i in f.invoices] == ["B"]
    assert "Prepayment" in f.unread[0][1]


def test_dates_come_in_the_erps_format_with_a_time_of_day_and_a_bad_one_names_its_row():
    f = read("id,vendor,number,amount,date,due date\nA,acme,INV-1,10.00,13/11/2026 00:00:00,13/12/2026\nB,acme,INV-2,10.00,2026-11-13,\n", InvoiceOptions(fmt=CSV_PRESETS["uk"], currency="GBP"))

    assert [str(i.issued) for i in f.invoices] == ["2026-11-13"] and str(f.invoices[0].due) == "2026-12-13"
    assert f.unread[0][0] == 3 and "is not %d/%m/%Y" in f.unread[0][1]


def test_a_two_digit_year_is_refused_under_a_four_digit_format_never_read_as_year_17():
    f = read("id,vendor,number,amount,date\nA,acme,INV-1,10.00,01/06/17\n", InvoiceOptions(fmt=CSV_PRESETS["uk"], currency="GBP"))

    assert f.invoices == () and "is not %d/%m/%Y" in f.unread[0][1]


def test_a_windows_1252_export_with_semicolons_and_german_numbers_is_read_and_said():
    text = "ID;Vendor;Number;Amount;Currency\n1;Müller GmbH;RE-1;1.234,50;EUR\n".encode("cp1252")
    f = read_invoice_file("de.csv", text, InvoiceOptions(fmt=CSV_PRESETS["de"]))

    assert [(i.vendor, i.amount, i.currency) for i in f.invoices] == [("Müller GmbH", Decimal("1234.50"), "EUR")]
    assert any("Windows-1252" in note for note in f.notes)


def test_totals_are_per_currency_bills_only_for_a_person_to_compare_with_the_erps_own_report():
    f = read("id,vendor,number,amount,currency,kind\nA,a,1,10.00,USD,Bill\nB,a,2,5.00,EUR,Bill\nC,a,3,2.00,USD,Credit\n")

    assert total_by_currency(f.invoices) == {"USD": Decimal("10.00"), "EUR": Decimal("5.00")}


def test_a_vendor_list_gives_each_company_name_as_a_name_the_bank_may_print():
    vendors = read_vendor_file("v.csv", (FILES / "vendors-list.csv").read_bytes())

    assert vendors == {"Acme Corp, Inc.": ["ACME GMBH"], "Globex LLC": ["Globex Holdings"]}


def test_two_vendors_that_are_one_name_once_punctuation_is_ignored_are_a_vendor_entered_twice():
    f = read("id,vendor,number,amount\nA,\"Acme Corp, Inc.\",1,1.00\nB,ACME CORP INC,2,1.00\n")

    with pytest.raises(ValueError, match="listed under both"):
        VendorDirectory(merged_vendors(f.invoices))


def test_a_vendor_files_phone_and_email_columns_are_the_contacts_a_callback_may_use_and_are_not_names():
    from app.domains.finance.rules.ledger_files import (
        read_vendor_contacts,
        read_vendor_file,
    )

    raw = b"Vendor,Company,Phone,Email\n\"Acme Corp, Inc.\",ACME GMBH,+1 (555) 010-0100,AP@Acme.Example\nGlobex LLC,Globex Holdings,not a number,\nInitech,,,\nAcme Corp\xc2\xa0Again,,555-0100,555-0100\n"

    contacts = read_vendor_contacts("vendors.csv", raw)

    assert contacts == {
        "Acme Corp, Inc.": [("phone", "+15550100100"), ("email", "ap@acme.example")],
        "Acme Corp\xa0Again": [("phone", "5550100")],
    }, "a value that is not a number or an address is left out, and a vendor with nothing usable is absent"
    assert read_vendor_file("vendors.csv", raw)["Acme Corp, Inc."] == ["ACME GMBH"], "the phone and the email are not names a bank may print"


def test_the_sample_vendor_list_gives_each_vendor_its_phone():
    from app.domains.finance.rules.ledger_files import read_vendor_contacts

    contacts = read_vendor_contacts("vendors-list.csv", (FILES / "vendors-list.csv").read_bytes())

    assert contacts == {"Acme Corp, Inc.": [("phone", "5550100")], "Globex LLC": [("phone", "5550101")]}

