"""The statement readers: MT940, camt.053 and a bank's CSV become the same `Statement` and `BankLine`s, and the existing footing check is what proves a reading right."""
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.domains.finance.rules.reconciliation import SOURCE_FORMATS, Direction
from app.domains.finance.rules.statement_files import (
    CSV_PRESETS,
    CsvOptions,
    StatementFileError,
    parse_camt053,
    parse_mt940,
    parse_statement_csv,
    parse_statement_file,
)
from app.domains.finance.rules.statements import (
    Statement,
    chain_gaps,
    statement_refusal,
)

ACCOUNT = "NL91ABNA0417164300"
FILES = Path(__file__).resolve().parents[4] / "scenarios" / "statements"

MT940 = """:20:STMT20261130
:25:NL91ABNA0417164300
:28C:00045/001
:60F:C261031EUR1000,00
:61:2611021102C500,00NTRFNONREF//BANKREF001
:86:166?00GUTSCHRIFT?10931?20INV-2026-0114 PAYMENT?21 THANK YOU?30ABNANL2A?31NL12ABNA0123456789?32ACME CORP
:61:2611051105D200,00NCHGNONREF//BANKREF002
:86:/TRCD/CHG/NAME/Bank charges/REMI/Monthly account fee
:61:261110D125,50NTRFINV-0107//BANKREF003
:86:Payment to Globex INV-0107 free text
:62F:C261130EUR1174,50
-
"""


def _camt(*, status: str = "<Sts>BOOK</Sts>", party: str = "<Dbtr><Nm>Acme Corp</Nm></Dbtr>", extra: str = "", closing: str = "1174.50") -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt><GrpHdr><MsgId>M1</MsgId></GrpHdr><Stmt><Id>S1</Id>
<Acct><Id><IBAN>{ACCOUNT}</IBAN></Id><Ccy>EUR</Ccy></Acct>
<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">1000.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-11-01</Dt></Dt></Bal>
<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">{closing}</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-11-30</Dt></Dt></Bal>
<Ntry><NtryRef>1</NtryRef><Amt Ccy="EUR">500.00</Amt><CdtDbtInd>CRDT</CdtDbtInd>{status}<BookgDt><Dt>2026-11-02</Dt></BookgDt><AcctSvcrRef>BANKREF001</AcctSvcrRef>
<NtryDtls><TxDtls><RltdPties>{party}</RltdPties><RmtInf><Ustrd>INV-2026-0114</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>
<Ntry><NtryRef>2</NtryRef><Amt Ccy="EUR">200.00</Amt><CdtDbtInd>DBIT</CdtDbtInd><Sts>BOOK</Sts><BookgDt><DtTm>2026-11-05T09:30:00</DtTm></BookgDt><AddtlNtryInf>Monthly account fee</AddtlNtryInf></Ntry>
<Ntry><NtryRef>3</NtryRef><Amt Ccy="EUR">125.50</Amt><CdtDbtInd>DBIT</CdtDbtInd><Sts>BOOK</Sts><BookgDt><Dt>2026-11-10</Dt></BookgDt>
<NtryDtls><TxDtls><RltdPties><Cdtr><Nm>Globex GmbH</Nm></Cdtr></RltdPties><RmtInf><Strd><RfrdDocInf><Nb>INV-0107</Nb></RfrdDocInf></Strd></RmtInf></TxDtls></NtryDtls></Ntry>
{extra}</Stmt></BkToCstmrStmt></Document>""".encode()


def _foots(parsed, label: str = "main") -> None:
    statement, lines = parsed.for_ledger(label)
    assert statement_refusal(statement, lines, len(parsed.unread)) is None


class TestMt940:
    def test_a_statement_is_read_and_foots(self):
        [parsed] = parse_mt940(MT940)
        assert (parsed.account, parsed.currency, parsed.opening, parsed.closing) == (ACCOUNT, "EUR", Decimal("1000.00"), Decimal("1174.50"))
        assert (parsed.start, parsed.end) == (date(2026, 10, 31), date(2026, 11, 30))
        assert [(ln.id, ln.posted, ln.amount, ln.direction) for ln in parsed.lines] == [
            ("BANKREF001", date(2026, 11, 2), Decimal("500.00"), Direction.IN),
            ("BANKREF002", date(2026, 11, 5), Decimal("200.00"), Direction.OUT),
            ("BANKREF003", date(2026, 11, 10), Decimal("125.50"), Direction.OUT),
        ]
        _foots(parsed)

    def test_the_three_shapes_of_the_information_field_are_read(self):
        [parsed] = parse_mt940(MT940)
        # subfields are put back together as the standard says, with no separator: the bank's own spaces are the only ones
        assert (parsed.lines[0].counterparty, parsed.lines[0].memo) == ("ACME CORP", "INV-2026-0114 PAYMENT THANK YOU")
        assert (parsed.lines[1].counterparty, parsed.lines[1].memo) == ("Bank charges", "Monthly account fee")
        assert (parsed.lines[2].counterparty, parsed.lines[2].memo) == ("", "Payment to Globex INV-0107 free text")  # free text names no counterparty: a person places it

    def test_an_invoice_number_cut_across_two_lines_is_whole_again(self):
        text = MT940.replace("?20INV-2026-0114 PAYMENT?21 THANK YOU", "?20RECHNUNG INV-2026-01?2114 DANKE")
        assert parse_mt940(text)[0].lines[0].memo == "RECHNUNG INV-2026-0114 DANKE"

    def test_a_direction_read_the_wrong_way_is_a_statement_that_does_not_foot(self):
        [parsed] = parse_mt940(MT940.replace("2611021102C500,00", "2611021102D500,00"))
        statement, lines = parsed.for_ledger("main")
        assert "line is missing or wrong" in (statement_refusal(statement, lines) or "")

    def test_reversals_move_money_the_other_way(self):
        text = MT940.replace("2611051105D200,00", "2611051105RC200,00").replace(":61:261110D125,50", ":61:261110RD125,50").replace("EUR1174,50", "EUR1425,50")
        [parsed] = parse_mt940(text)
        assert [ln.direction for ln in parsed.lines] == [Direction.IN, Direction.OUT, Direction.IN]  # RC reverses a credit (out), RD reverses a debit (in)
        _foots(parsed)

    def test_pages_of_one_statement_are_one_statement(self):
        page1 = ":20:P1\n:25:ACC\n:60F:C261031EUR1000,00\n:61:2611021102C500,00NTRFNONREF//R1\n:62M:C261115EUR1500,00\n-\n"
        page2 = ":20:P2\n:25:ACC\n:60M:C261115EUR1500,00\n:61:2611201120D100,00NTRFNONREF//R2\n:62F:C261130EUR1400,00\n-\n"
        [parsed] = parse_mt940(page1 + page2)
        assert (parsed.opening, parsed.closing, len(parsed.lines)) == (Decimal("1000.00"), Decimal("1400.00"), 2)
        _foots(parsed)

    def test_a_missing_page_is_named(self):
        page1 = ":20:P1\n:25:ACC\n:60F:C261031EUR1000,00\n:62M:C261115EUR1500,00\n-\n"
        page2 = ":20:P2\n:25:ACC\n:60M:C261116EUR1600,00\n:62F:C261130EUR1600,00\n-\n"
        with pytest.raises(StatementFileError, match="a page is missing"):
            parse_mt940(page1 + page2)

    def test_lines_the_bank_gave_one_reference_keep_it_with_a_number(self):
        text = ":20:A\n:25:ACC\n:60F:C261031EUR0,00\n:61:2611021102C5,00NTRFNONREF\n:61:2611021102C7,00NTRFNONREF\n:62F:C261130EUR12,00\n"
        ids = [ln.id for ln in parse_mt940(text)[0].lines]
        assert ids == ["20261130-0001", "20261130-0002"]  # NONREF is no reference at all: the id comes from the statement and the position

    def test_a_year_end_booking_date_takes_the_next_year(self):
        text = ":20:A\n:25:ACC\n:60F:C261229EUR0,00\n:61:2612300102C100,00NTRFREF1//B1\n:62F:C270102EUR100,00\n"
        [parsed] = parse_mt940(text)
        assert parsed.lines[0].posted == date(2027, 1, 2)
        _foots(parsed)

    def test_a_statement_line_it_cannot_read_is_reported_not_dropped(self):
        [parsed] = parse_mt940(MT940.replace(":61:2611051105D200,00NCHGNONREF//BANKREF002", ":61:garbage"))
        assert [where for where, _ in parsed.unread] == ["line 2 of statement STMT20261130"]
        assert statement_refusal(*parsed.for_ledger("main"), len(parsed.unread)) is not None

    def test_a_zero_entry_is_left_out_and_said(self):
        [parsed] = parse_mt940(MT940.replace(":61:261110D125,50NTRFINV-0107//BANKREF003", ":61:261110D0,00NTRFINFO//BANKREF003").replace("EUR1174,50", "EUR1300,00"))
        assert len(parsed.lines) == 2 and "zero amount" in parsed.notes[0]
        _foots(parsed)

    def test_the_swift_envelope_is_ignored(self):
        text = "{1:F01BANKNL2AAXXX0000000000}{2:O9401200261130BANKNL2AAXXX00000000002611301200N}{4:\n" + MT940 + "}{5:{CHK:ABC}}"
        assert len(parse_mt940(text)[0].lines) == 3

    def test_a_file_of_several_statements_each_under_its_own_header_line(self):
        """ING writes `:940:` before every statement. It is not a tag and not the tail of the closing balance above it."""
        two = (FILES / "ing-nl-mt940.sta").read_text(encoding="utf-8") + (
            ":940:\n:20:INGEUR261231\n:25:NL20INGB0001234567EUR\n:28C:00113/001\n:60F:C261130EUR15717,50\n:61:2612021202C100,00NTRFNONREF\n:86:/REMI/USTD//x/\n:62F:C261231EUR15817,50\n-\n"
        )
        parsed = parse_mt940(two)
        assert [(p.start.month, p.end.month, p.closing) for p in parsed] == [(10, 11, Decimal("15717.50")), (11, 12, Decimal("15817.50"))]
        for statement in parsed:
            _foots(statement)

    def test_a_file_without_a_statement_is_refused(self):
        with pytest.raises(StatementFileError, match="not an MT940 file"):
            parse_mt940("hello")

    def test_a_statement_without_balances_cannot_be_checked(self):
        with pytest.raises(StatementFileError, match="no opening"):
            parse_mt940(":20:A\n:25:ACC\n:61:2611021102C5,00NTRFREF//B\n")

    def test_a_yen_statement_has_no_decimals(self):
        text = ":20:A\n:25:ACC\n:60F:C261031JPY1000000,\n:61:2611021102D250000,NTRFREF//B1\n:62F:C261130JPY750000,\n"
        [parsed] = parse_mt940(text)
        assert parsed.lines[0].amount == Decimal(250000)
        _foots(parsed)


def _mt(*entries: str, opening: str = "C261031EUR1000,00", closing: str = "C261130EUR1100,00", header: str = ":25:NL91ABNA0417164300\n") -> str:
    return f":20:T1\n{header}:60F:{opening}\n" + "\n".join(entries) + f"\n:62F:{closing}\n-\n"


class TestMt940AsRealBanksWriteIt:
    """Each case is a layout a bank's real file had that the first reader refused or misread, found by running third-party sample files through it (pattern 191). The content is invented."""

    def test_an_entry_date_of_four_blanks_is_a_booking_on_the_value_date(self):
        [parsed] = parse_mt940(_mt(":61:261102    CD100,00NMSCNONREF//B1\n:86:payment", closing="C261130EUR1100,00"))  # Citi: blanks where the MMDD would be, and the funds code D (USD) after the mark
        assert [(ln.posted, ln.amount, ln.direction) for ln in parsed.lines] == [(date(2026, 11, 2), Decimal("100.00"), Direction.IN)]
        _foots(parsed)

    def test_a_transaction_type_may_begin_with_f_or_s_and_hold_blanks(self):
        [parsed] = parse_mt940(_mt(":61:2611021102C60,5FMSC01916//NONREF\n:61:2611031103DF40,50S   X\n", closing="C261130EUR1020,00"))  # PostFinance's F and Sberbank's S with three blanks
        assert [ln.amount for ln in parsed.lines] == [Decimal("60.50"), Decimal("40.50")]
        _foots(parsed)

    def test_a_banks_own_two_letter_tag_is_not_glued_to_the_account_before_it(self):
        [parsed] = parse_mt940(_mt(":61:2611021102C100,00NTRFNONREF", header=":25:NL91ABNA0417164300\n:NS:22JOHN DOE\n23John Doe\n"))  # Sberbank's :NS: block
        assert parsed.account == ACCOUNT

    def test_a_bank_that_sends_one_narrative_line_per_86_keeps_all_of_them(self):
        [parsed] = parse_mt940(_mt(":61:261102D100,00N0440121470966 W.P. Jansen\n:86:BETALINGSKENM. 123456789\n:86:FACTUURNUMMER INV-2026-0114\n", closing="C261130EUR900,00"))  # Rabobank
        assert "INV-2026-0114" in parsed.lines[0].memo and "123456789" in parsed.lines[0].memo

    def test_an_86_after_the_closing_balance_is_about_the_statement_and_not_the_last_line(self):
        text = _mt(":61:2611021102C100,00NTRFNONREF\n:86:the payment's own text") .replace("-\n", ":86:D000004C000002D25,24C28,71\n-\n")  # ING's totals line
        [parsed] = parse_mt940(text)
        assert parsed.lines[0].memo == "the payment's own text"

    def test_the_currencies_a_bank_statement_is_in_are_known(self):
        [parsed] = parse_mt940(_mt(":61:261102CF2402,00NTRFNONREF", opening="C261031HUF627311,30", closing="C261130HUF629713,30"))  # a Hungarian bank
        assert (parsed.currency, parsed.closing) == ("HUF", Decimal("629713.30"))
        _foots(parsed)

    def test_a_currency_the_ledger_cannot_hold_without_rounding_is_still_refused(self):
        with pytest.raises(StatementFileError, match="KWD"):
            parse_mt940(_mt(":61:261102C1,000NTRFNONREF", opening="C261031KWD0,000", closing="C261130KWD1,000"))


class TestCamt053:
    def test_a_statement_is_read_and_foots(self):
        [parsed] = parse_camt053(_camt())
        assert (parsed.account, parsed.currency, parsed.opening, parsed.closing) == (ACCOUNT, "EUR", Decimal("1000.00"), Decimal("1174.50"))
        assert [(ln.id, ln.posted, ln.amount, ln.direction, ln.counterparty, ln.memo) for ln in parsed.lines] == [
            ("BANKREF001", date(2026, 11, 2), Decimal("500.00"), Direction.IN, "Acme Corp", "INV-2026-0114"),
            ("2", date(2026, 11, 5), Decimal("200.00"), Direction.OUT, "", "Monthly account fee"),
            ("3", date(2026, 11, 10), Decimal("125.50"), Direction.OUT, "Globex GmbH", "INV-0107"),
        ]
        _foots(parsed)

    def test_a_date_written_straight_in_the_element_is_read(self):
        raw = _camt().decode().replace("<Dt><Dt>2026-11-01</Dt></Dt>", "<Dt>2026-11-01</Dt>").replace("<Dt><Dt>2026-11-30</Dt></Dt>", "<Dt>2026-11-30</Dt>")  # openpetra's test file: no inner Dt in a balance
        assert raw.count("<Dt>2026-11-01</Dt>") == 1 and "<Dt><Dt>2026-11-01" not in raw
        [parsed] = parse_camt053(raw.encode())
        assert (parsed.opening, parsed.closing, parsed.end) == (Decimal("1000.00"), Decimal("1174.50"), date(2026, 11, 30))

    def test_the_newer_schema_with_a_nested_party_and_a_coded_status(self):
        raw = _camt(status="<Sts><Cd>BOOK</Cd></Sts>", party="<Dbtr><Pty><Nm>Acme Corp</Nm></Pty></Dbtr>")
        [parsed] = parse_camt053(raw.replace(b"camt.053.001.02", b"camt.053.001.08"))
        assert parsed.lines[0].counterparty == "Acme Corp"
        _foots(parsed)

    def test_an_entry_not_yet_booked_is_left_out_and_said(self):
        pending = '<Ntry><Amt Ccy="EUR">999.00</Amt><CdtDbtInd>DBIT</CdtDbtInd><Sts>PDNG</Sts><BookgDt><Dt>2026-11-29</Dt></BookgDt></Ntry>'
        [parsed] = parse_camt053(_camt(extra=pending))
        assert len(parsed.lines) == 3 and "not booked" in parsed.notes[0]
        _foots(parsed)

    def test_a_balance_that_the_lines_do_not_explain_is_refused_with_how_far_off(self):
        [parsed] = parse_camt053(_camt(closing="1180.00"))
        reason = statement_refusal(*parsed.for_ledger("main"))
        assert reason is not None and "5.50 more than the lines explain" in reason

    def test_a_batch_booking_has_no_single_counterparty(self):
        batch = """<Ntry><NtryRef>4</NtryRef><Amt Ccy="EUR">30.00</Amt><CdtDbtInd>DBIT</CdtDbtInd><Sts>BOOK</Sts><BookgDt><Dt>2026-11-12</Dt></BookgDt><NtryDtls>
<TxDtls><RltdPties><Cdtr><Nm>A Ltd</Nm></Cdtr></RltdPties><RmtInf><Ustrd>INV-1</Ustrd></RmtInf></TxDtls>
<TxDtls><RltdPties><Cdtr><Nm>B Ltd</Nm></Cdtr></RltdPties><RmtInf><Ustrd>INV-2</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>"""
        [parsed] = parse_camt053(_camt(extra=batch, closing="1144.50"))
        assert (parsed.lines[-1].counterparty, parsed.lines[-1].memo) == ("", "INV-1 | INV-2")
        _foots(parsed)

    def test_several_statements_in_one_file(self):
        one = _camt().decode()
        stmt = one[one.index("<Stmt>") : one.index("</Stmt>") + 7]
        both = one.replace(stmt, stmt + stmt.replace("S1", "S2").replace(ACCOUNT, "DE89370400440532013000"))
        assert [p.account for p in parse_camt053(both.encode())] == [ACCOUNT, "DE89370400440532013000"]

    def test_a_document_type_declaration_is_refused(self):
        with pytest.raises(StatementFileError, match="document type"):
            parse_camt053(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><Document><Stmt/></Document>')

    def test_a_file_that_is_not_a_statement_is_refused(self):
        with pytest.raises(StatementFileError, match=r"not a camt\.053 file"):
            parse_camt053(b"<Document><CstmrCdtTrfInitn/></Document>")
        with pytest.raises(StatementFileError, match="not valid XML"):
            parse_camt053(b"<Document><Stmt></Document>")

    def test_a_statement_without_a_closing_balance_cannot_be_checked(self):
        raw = _camt().decode()
        broken = raw.replace("<Cd>CLBD</Cd>", "<Cd>CLAV</Cd>")
        with pytest.raises(StatementFileError, match="no booked opening"):
            parse_camt053(broken.encode())


CSV_B = SOURCE_FORMATS["bank_b"]  # 31/10/2026 and 1.234,50


def _options(**kw):
    return CsvOptions(**{"fmt": CSV_B, "account": "main", "currency": "EUR", **kw})


class TestCsv:
    SIGNED = "Datum;Betrag;Beschreibung;Name;Referenz\n02/11/2026;500,00;INV-2026-0114;ACME CORP;R1\n05/11/2026;-200,00;Kontogebuehr;Bank;R2\n10/11/2026;-125,50;INV-0107;GLOBEX GMBH;R3\n"

    def test_a_signed_column_needs_to_be_told_which_sign_is_money_out(self):
        with pytest.raises(StatementFileError, match="negative amount is money out or money in"):
            parse_statement_csv(self.SIGNED.replace("Datum", "Date").replace("Betrag", "Amount"), _options(opening=Decimal(1000), closing=Decimal("1174.50")))

    def test_a_signed_export_foots_once_the_sign_is_said(self):
        text = self.SIGNED.replace("Datum", "Date").replace("Betrag", "Amount").replace("Beschreibung", "Description").replace("Referenz", "Transaction ID")
        parsed = parse_statement_csv(text, _options(negative_is=Direction.OUT, opening=Decimal("1000.00"), closing=Decimal("1174.50")))
        first = parsed.lines[0]
        assert (first.amount, first.direction, first.memo, first.counterparty) == (Decimal("500.00"), Direction.IN, "INV-2026-0114", "ACME CORP")
        assert parsed.lines[1].direction is Direction.OUT
        _foots(parsed)

    def test_the_wrong_sign_convention_is_a_statement_that_does_not_foot(self):
        text = self.SIGNED.replace("Datum", "Date").replace("Betrag", "Amount").replace("Beschreibung", "Description").replace("Referenz", "Transaction ID")
        parsed = parse_statement_csv(text, _options(negative_is=Direction.IN, opening=Decimal("1000.00"), closing=Decimal("1174.50")))
        assert statement_refusal(*parsed.for_ledger("main")) is not None

    def test_debit_and_credit_columns_say_the_direction_themselves(self):
        text = "Date;Debit;Credit;Description\n02/11/2026;;1.500,00;INV-0114\n05/11/2026;200,00;;fee\n"
        parsed = parse_statement_csv(text, _options(opening=Decimal("0"), closing=Decimal("1300.00")))
        assert [(ln.amount, ln.direction) for ln in parsed.lines] == [(Decimal("1500.00"), Direction.IN), (Decimal("200.00"), Direction.OUT)]
        _foots(parsed)

    def test_a_running_balance_gives_the_balances_and_checks_every_line(self):
        text = "Date;Amount;Description;Balance\n02/11/2026;500,00;a;1.500,00\n05/11/2026;-200,00;b;1.300,00\n"
        parsed = parse_statement_csv(text, _options(negative_is=Direction.OUT))
        assert (parsed.opening, parsed.closing) == (Decimal("1000.00"), Decimal("1300.00"))
        _foots(parsed)

    def test_a_newest_first_export_is_put_in_order_by_its_balances(self):
        text = "Date;Amount;Description;Balance\n05/11/2026;-200,00;b;1.300,00\n02/11/2026;500,00;a;1.500,00\n"
        parsed = parse_statement_csv(text, _options(negative_is=Direction.OUT))
        assert [ln.memo for ln in parsed.lines] == ["a", "b"] and parsed.opening == Decimal("1000.00")

    def test_a_balance_that_breaks_the_chain_names_the_row(self):
        text = "Date;Amount;Description;Balance\n02/11/2026;500,00;a;1.500,00\n05/11/2026;-200,00;b;1.250,00\n"
        parsed = parse_statement_csv(text, _options(negative_is=Direction.OUT, opening=Decimal("1000.00"), closing=Decimal("1300.00")))
        assert parsed.unread and parsed.unread[0][0] == "row 2" and "missing, doubled or out of order" in parsed.unread[0][1]

    def test_a_broken_chain_with_no_balances_given_says_so_and_not_that_the_file_has_none(self):
        text = "Date;Amount;Description;Balance\n02/11/2026;500,00;a;1.500,00\n05/11/2026;-200,00;b;1.250,00\n"
        with pytest.raises(StatementFileError, match=r"running balances do not follow.*row 2.*missing, doubled or out of order") as caught:
            parse_statement_csv(text, _options(negative_is=Direction.OUT))
        assert "does not state its balances" not in str(caught.value)

    def test_a_row_with_no_booking_date_is_not_booked_yet_and_is_left_out_and_said(self):
        text = "Booking date;Amount;Description\n;-4,20;kiosk\n02/11/2026;500,00;payment\n"  # a pending row of some banks' exports has no date
        parsed = parse_statement_csv(text, _options(negative_is=Direction.OUT, opening=Decimal("0"), closing=Decimal("500.00")))
        assert [ln.memo for ln in parsed.lines] == ["payment"] and any("not booked yet" in n for n in parsed.notes) and not parsed.unread
        _foots(parsed)

    def test_a_time_of_day_after_the_date_is_not_part_of_the_day(self):
        text = "Completed Date,Amount,Description\n2026-11-02 08:10:12,500.00,a\n2026-11-03T09:00:00Z,-100.00,b\n 2026-11-04 10:00:00,-50.00,c\n"
        parsed = parse_statement_csv(text, CsvOptions(fmt=SOURCE_FORMATS["bank_a"], account="main", currency="USD", negative_is=Direction.OUT, opening=Decimal("0"), closing=Decimal("350.00")))
        assert [ln.posted for ln in parsed.lines] == [date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4)]

    def test_a_british_banks_day_first_dates_with_a_dot_decimal_are_read_by_the_uk_presets_and_a_mismatched_year_is_refused(self):
        text = "Date,Description,Amount\n02/11/2026,payment,\"1,234.50\"\n03/11/26,other,-34.50\n"
        parsed = parse_statement_csv(text, CsvOptions(fmt=CSV_PRESETS["uk"], account="main", currency="GBP", negative_is=Direction.OUT, opening=Decimal("0"), closing=Decimal("1200.00")))
        short = parse_statement_csv(text, CsvOptions(fmt=CSV_PRESETS["uk-short"], account="main", currency="GBP", negative_is=Direction.OUT, opening=Decimal("0"), closing=Decimal("-34.50")))

        assert [(ln.posted, ln.amount) for ln in parsed.lines] == [(date(2026, 11, 2), Decimal("1234.50"))]
        assert parsed.unread[0][1] == "date '03/11/26' is not %d/%m/%Y"  # never read as the year 26
        assert [ln.posted for ln in short.lines] == [date(2026, 11, 3)] and "02/11/2026" in short.unread[0][1]

    def test_a_row_whose_state_says_the_money_has_not_moved_is_left_out_and_said(self):
        text = "Date,Amount,Description,State\n2026-11-02,500.00,a,COMPLETED\n2026-11-03,-100.00,b,PENDING\n2026-11-04,-50.00,c,DECLINED\n"
        parsed = parse_statement_csv(text, CsvOptions(fmt=SOURCE_FORMATS["bank_a"], account="main", currency="USD", negative_is=Direction.OUT, opening=Decimal("0"), closing=Decimal("500.00")))
        assert [ln.memo for ln in parsed.lines] == ["a"] and len([n for n in parsed.notes if "not booked" in n]) == 2

    def test_a_csv_with_no_balances_at_all_cannot_be_checked(self):
        with pytest.raises(StatementFileError, match="does not state its balances"):
            parse_statement_csv("Date;Amount;Description\n02/11/2026;5,00;a\n", _options(negative_is=Direction.OUT))

    def test_a_row_it_cannot_read_is_reported_with_its_position(self):
        parsed = parse_statement_csv("Date;Amount;Description\n31/02/2026;5,00;a\n02/11/2026;7,00;b\n", _options(negative_is=Direction.IN, opening=Decimal(0), closing=Decimal(7)))
        assert parsed.unread[0][0] == "row 1" and len(parsed.lines) == 1

    def test_a_file_without_a_date_or_an_amount_column_is_refused(self):
        with pytest.raises(StatementFileError, match="no row of column names"):
            parse_statement_csv("When;Amount\n1;2\n", _options())
        with pytest.raises(StatementFileError, match="no row of column names"):
            parse_statement_csv("Date;Thing\n1;2\n", _options())


class TestByContent:
    def test_the_format_is_found_by_the_content(self):
        assert parse_statement_file("a.txt", _camt())[0].account == ACCOUNT
        assert parse_statement_file("a.xml", MT940.encode())[0].account == ACCOUNT

    def test_a_csv_needs_its_options(self):
        with pytest.raises(StatementFileError, match="read as a CSV"):
            parse_statement_file("a.csv", b"Date;Amount\n1;2\n")

    def test_a_file_that_is_not_utf8_is_read_as_windows_1252_and_says_so(self):
        raw = MT940.replace("ACME CORP", "MÜLLER GMBH").encode("cp1252")
        [parsed] = parse_statement_file("a.sta", raw)
        assert parsed.lines[0].counterparty == "MÜLLER GMBH" and "Windows-1252" in parsed.notes[0]


class TestChain:
    def _s(self, end: str, opening: str, closing: str, account: str = "main") -> Statement:
        return Statement(account, "EUR", date.fromisoformat(end).replace(day=1), date.fromisoformat(end), Decimal(opening), Decimal(closing))

    def test_statements_that_join_have_no_gap(self):
        assert chain_gaps([self._s("2026-10-31", "0", "100"), self._s("2026-11-30", "100", "250")]) == []

    def test_a_statement_that_does_not_open_where_the_last_closed_is_a_gap(self):
        [gap] = chain_gaps([self._s("2026-12-31", "250", "300"), self._s("2026-10-31", "0", "100"), self._s("2026-11-30", "180", "250")])
        assert "ending 2026-10-31 closes at 100" in gap and "opens at 180" in gap

    def test_two_accounts_are_not_chained_to_each_other(self):
        assert chain_gaps([self._s("2026-10-31", "0", "100"), self._s("2026-11-30", "5", "9", account="ops")]) == []
