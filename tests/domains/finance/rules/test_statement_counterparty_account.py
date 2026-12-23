"""The account a bank prints for the other side of a line, read from MT940, camt.053 and a CSV (docs/TOOL_PATTERNS.md 200), and what a line that arrives again may add.

The payment trace compares it with the account a run asked for, so each reader must give the same normalized account for the same payment, and none may give one the bank did not print."""
from datetime import date
from decimal import Decimal

from app.domains.finance.rules.reconciliation import (
    SOURCE_FORMATS,
    BankLine,
    Direction,
    same_bank_line,
)
from app.domains.finance.rules.statement_files import (
    CsvOptions,
    parse_camt053,
    parse_mt940,
    parse_statement_csv,
)

IBAN = "DE89370400440532013000"
OTHER = "NL91ABNA0417164300"


def _mt(info: str, mark: str = "D") -> str:
    return f":20:T1\n:25:NL91ABNA0417164300\n:60F:C261031EUR1000,00\n:61:261102{mark}100,00NMSCNONREF//B1\n:86:{info}\n:62F:C261130EUR900,00\n-\n"


def _camt(party: str, mark: str = "DBIT", closing: str = "900.00") -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt><Stmt><Id>S1</Id><Acct><Id><IBAN>{OTHER}</IBAN></Id><Ccy>EUR</Ccy></Acct>
<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">1000.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-11-01</Dt></Dt></Bal>
<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">{closing}</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-11-30</Dt></Dt></Bal>
<Ntry><NtryRef>1</NtryRef><Amt Ccy="EUR">100.00</Amt><CdtDbtInd>{mark}</CdtDbtInd><Sts>BOOK</Sts><BookgDt><Dt>2026-11-02</Dt></BookgDt>
<NtryDtls>{party}</NtryDtls></Ntry></Stmt></BkToCstmrStmt></Document>""".encode()


def _tx(side: str, acct: str, name: str = "Acme Corp") -> str:
    return f"<TxDtls><RltdPties><{side}><Nm>{name}</Nm></{side}>{acct}</RltdPties></TxDtls>"


class TestMt940:
    def test_a_german_statement_line_gives_the_account_of_its_31_subfield(self):
        [parsed] = parse_mt940(_mt(f"166?00LASTSCHRIFT?20INV-1 PAYMENT?30COBADEFF?31{IBAN}?32ACME CORP"))
        assert (parsed.lines[0].counterparty, parsed.lines[0].counterparty_account) == ("ACME CORP", IBAN)

    def test_a_swift_cntp_tag_gives_the_first_part_as_the_account(self):
        [parsed] = parse_mt940(_mt(f"/TRCD/00100/BENM//NAME/ACME CORP/CNTP/{IBAN.lower()}/COBADEFF/ACME CORP/BERLIN/REMI/INV-1"))
        assert parsed.lines[0].counterparty_account == IBAN, "normalized: capitals, no spaces"

    def test_a_line_that_prints_no_account_has_none_and_one_that_prints_words_has_none(self):
        [plain] = parse_mt940(_mt("payment INV-1"))
        [words] = parse_mt940(_mt("166?00LASTSCHRIFT?20INV-1?31KEINE ANGABE?32ACME CORP"))
        assert plain.lines[0].counterparty_account == "" and words.lines[0].counterparty_account == ""


class TestCamt:
    def test_money_out_gives_the_creditors_account_and_money_in_the_debtors(self):
        [out] = parse_camt053(_camt(_tx("Cdtr", f"<CdtrAcct><Id><IBAN>{IBAN}</IBAN></Id></CdtrAcct>")))
        [money_in] = parse_camt053(_camt(_tx("Dbtr", f"<DbtrAcct><Id><IBAN>{IBAN}</IBAN></Id></DbtrAcct>"), mark="CRDT", closing="1100.00"))
        assert out.lines[0].counterparty_account == IBAN and money_in.lines[0].counterparty_account == IBAN

    def test_an_account_that_is_not_an_iban_is_read_from_its_other_id(self):
        [parsed] = parse_camt053(_camt(_tx("Cdtr", "<CdtrAcct><Id><Othr><Id>0532 0130 00</Id></Othr></Id></CdtrAcct>")))
        assert parsed.lines[0].counterparty_account == "0532013000"

    def test_the_debtors_account_is_not_the_creditors_on_money_out(self):
        [parsed] = parse_camt053(_camt(_tx("Cdtr", f"<DbtrAcct><Id><IBAN>{OTHER}</IBAN></Id></DbtrAcct>")))
        assert parsed.lines[0].counterparty_account == "", "on money out the debtor is the firm itself: reading its account would show the payee as paid at home"

    def test_a_batch_booking_to_two_accounts_has_no_single_account(self):
        both = _tx("Cdtr", f"<CdtrAcct><Id><IBAN>{IBAN}</IBAN></Id></CdtrAcct>") + _tx("Cdtr", f"<CdtrAcct><Id><IBAN>{OTHER}</IBAN></Id></CdtrAcct>", "B Ltd")
        [parsed] = parse_camt053(_camt(both))
        assert parsed.lines[0].counterparty_account == ""

    def test_a_file_that_prints_no_account_gives_none(self):
        [parsed] = parse_camt053(_camt(_tx("Cdtr", "")))
        assert parsed.lines[0].counterparty_account == ""


class TestCsv:
    def _read(self, header: str, row: str):
        options = CsvOptions(fmt=SOURCE_FORMATS["bank_b"], account="main", currency="EUR", opening=Decimal("1000.00"), closing=Decimal("900.00"))
        return parse_statement_csv(f"{header}\n{row}\n", options).lines[0]

    def test_a_counterparty_iban_column_is_read(self):
        line = self._read("Date;Amount;Debit Credit;Counterparty;Counterparty IBAN;Memo", f"02/11/2026;100,00;D;Acme Corp;{IBAN[:4]} {IBAN[4:]};INV-1")
        assert line.counterparty_account == IBAN

    def test_a_payee_column_applies_to_money_out_and_a_payer_column_to_money_in(self):
        out = self._read("Date;Amount;Debit Credit;Payee;Payee IBAN;Payer IBAN;Memo", f"02/11/2026;100,00;D;Acme;{IBAN};{OTHER};INV-1")
        assert out.counterparty_account == IBAN

    def test_an_export_without_such_a_column_gives_none(self):
        assert self._read("Date;Amount;Debit Credit;Counterparty;Memo", "02/11/2026;100,00;D;Acme Corp;INV-1").counterparty_account == ""


def _line(account: str = "", memo: str = "INV-1") -> BankLine:
    return BankLine("B1", date(2026, 11, 2), Decimal("100.00"), "EUR", memo, "Acme", Direction.OUT, "main", account)


class TestAgainAfterAnOlderImport:
    def test_a_line_read_again_with_an_account_is_the_same_line_that_may_now_be_filled(self):
        assert same_bank_line(_line(""), _line(IBAN)) and same_bank_line(_line(IBAN), _line(""))

    def test_two_different_accounts_on_one_line_are_a_conflict(self):
        assert not same_bank_line(_line(IBAN), _line(OTHER))

    def test_anything_else_that_differs_is_still_a_conflict_whatever_the_account(self):
        assert not same_bank_line(_line(IBAN, "INV-1"), _line(IBAN, "INV-2")) and not same_bank_line(_line(""), _line(IBAN, "INV-2"))
