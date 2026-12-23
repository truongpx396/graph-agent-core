"""Reading a payment file: a CSV or a pain.001, what is reported when a row cannot be read, and what is refused whole."""
from decimal import Decimal

import pytest

from app.domains.finance.rules.payment_files import (
    MAX_LINES,
    BatchFileError,
    parse_batch,
    parse_csv,
    parse_pain001,
)

CSV = """Payee,IBAN,Amount,Currency,Reference,Invoice No
Acme Corp,DE89 3704 0044 0532 0130 00,"1,000.50",USD,INV-0001,
Globex GmbH,GB82 WEST 1234 5698 7654 32,750.00,eur,thanks,INV-0003
"""

PAIN = """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.001.001.03">
  <CstmrCdtTrfInitn>
    <PmtInf>
      <CdtTrfTxInf>
        <Amt><InstdAmt Ccy="EUR">750.00</InstdAmt></Amt>
        <Cdtr><Nm>Globex GmbH</Nm></Cdtr>
        <CdtrAcct><Id><IBAN>GB82WEST12345698765432</IBAN></Id></CdtrAcct>
        <RmtInf><Ustrd>Payment</Ustrd><Strd><RfrdDocInf><Nb>INV-0003</Nb></RfrdDocInf></Strd></RmtInf>
      </CdtTrfTxInf>
      <CdtTrfTxInf>
        <Amt><InstdAmt Ccy="USD">12.50</InstdAmt></Amt>
        <Cdtr><Nm>Acme Corp</Nm></Cdtr>
        <CdtrAcct><Id><Othr><Id>000123456</Id></Othr></Id></CdtrAcct>
        <RmtInf><Ustrd>INV 1</Ustrd><Ustrd>and 2</Ustrd></RmtInf>
      </CdtTrfTxInf>
    </PmtInf>
  </CstmrCdtTrfInitn>
</Document>"""


def test_a_csv_is_read_with_its_columns_found_by_name_whatever_their_order_or_case():
    lines, unread = parse_csv(CSV)

    assert unread == []
    assert [(ln.n, ln.payee, ln.amount, ln.currency, ln.reference, ln.invoice) for ln in lines] == [
        (1, "Acme Corp", Decimal("1000.50"), "USD", "INV-0001", ""),
        (2, "Globex GmbH", Decimal("750.00"), "EUR", "thanks", "INV-0003"),
    ]
    reordered, _ = parse_csv("currency,amount,beneficiary,account\nUSD,5.00,Acme Corp,123\n")
    assert reordered[0].payee == "Acme Corp" and reordered[0].amount == Decimal("5.00")


def test_a_row_that_cannot_be_read_is_reported_by_its_position_and_the_others_are_kept():
    lines, unread = parse_csv("payee,account,amount,currency\nAcme,1,abc,USD\nAcme,2,5.00,USD\n,3,5.00,USD\nAcme,4,5.00,XXX\nAcme,5,-5.00,USD\n")

    assert [ln.account for ln in lines] == ["2"]
    assert [(row, why.split(" ")[0]) for row, why in unread] == [("row 1", "amount"), ("row 3", "payee"), ("row 4", "currency"), ("row 5", "amount")]


def test_a_file_without_the_columns_a_payment_needs_is_refused_whole_and_says_which():
    with pytest.raises(BatchFileError, match="no column for account, currency"):
        parse_csv("payee,amount\nAcme,5.00\n")
    with pytest.raises(BatchFileError, match="empty"):
        parse_csv("\n \n")


def test_a_pain001_is_read_with_the_iban_the_other_id_the_remittance_and_the_referred_invoice():
    lines, unread = parse_pain001(PAIN.encode())

    assert unread == []
    assert [(ln.payee, ln.account, str(ln.amount), ln.currency, ln.reference, ln.invoice) for ln in lines] == [
        ("Globex GmbH", "GB82WEST12345698765432", "750.00", "EUR", "Payment", "INV-0003"),
        ("Acme Corp", "000123456", "12.50", "USD", "INV 1 and 2", ""),
    ]


def test_a_file_is_read_by_its_content_not_its_name():
    assert len(parse_batch("whatever.txt", PAIN.encode())[0]) == 2
    assert len(parse_batch("batch.xml", CSV.encode())[0]) == 2
    assert len(parse_batch("bom.csv", b"\xef\xbb\xbf" + CSV.encode())[0]) == 2


@pytest.mark.parametrize(
    "raw",
    [
        b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY a "aaaa">]><Document><CdtTrfTxInf/></Document>',
        b'<?xml version="1.0"?><!DOCTYPE x SYSTEM "file:///etc/passwd"><Document/>',
    ],
)
def test_an_xml_file_that_declares_a_document_type_is_refused_before_it_is_parsed(raw):
    with pytest.raises(BatchFileError, match="document type"):
        parse_pain001(raw)


def test_xml_that_is_not_a_payment_file_or_not_xml_is_refused():
    with pytest.raises(BatchFileError, match="no credit transfer"):
        parse_pain001(b"<Document><Other/></Document>")
    with pytest.raises(BatchFileError, match="not valid XML"):
        parse_pain001(b"<Document><CdtTrfTxInf></Document>")
    with pytest.raises(BatchFileError, match="not UTF-8"):
        parse_batch("x.csv", b"\xff\xfe\x00bad")


def test_a_batch_larger_than_a_person_can_look_at_is_refused_whole():
    big = "payee,account,amount,currency\n" + "Acme,1,5.00,USD\n" * (MAX_LINES + 1)

    with pytest.raises(BatchFileError, match="at most"):
        parse_csv(big)
