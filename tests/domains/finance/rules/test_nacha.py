"""The NACHA file (app/domains/finance/rules/nacha.py, docs/TOOL_PATTERNS.md 201): pure, no store, no clock.

Every file is read back by `nacha_check.problems`, which was written apart from the writer and recomputes the record widths, the entry hash, the totals, the counts and the block padding from the format's own
column positions. The validator is itself tried on files made wrong, so that a pass means something."""
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.domains.finance.rules.nacha import AchOrigin, parse_ach_origin, render_nacha
from app.domains.finance.rules.payment_run import RunLine
from tests.domains.finance.rules import nacha_check

ORIGIN = AchOrigin("021000021", "1234567890", "Jpmorgan Chase")
CREATED = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)
DAY = date(2026, 12, 15)
RUN = "abc123abc123"


def pay(n: int, amount: str = "900.00", account: str = "011401533:000123456789", payee: str = "Acme Corp", number: str = "INV-0110", currency: str = "USD", ref: str | None = None) -> RunLine:
    return RunLine(n, f"ERP-{n}", number, "acme", payee, account, Decimal(amount), currency, ref or f"{RUN}-{n:03d}")


def file(*lines: RunLine, name: str = "Northbridge for Ecorp") -> str:
    return render_nacha(lines, origin=ORIGIN, company_name=name, created=CREATED, effective_on=DAY)


def test_one_payment_is_a_well_formed_file_with_the_header_the_batch_the_entry_its_addenda_and_the_controls():
    text = file(pay(1))

    assert nacha_check.problems(text) == []
    records = text.splitlines()
    assert [r[0] for r in records] == list("1567899999"), "header, batch, entry, addenda, batch control, file control, then filler up to a block of ten"
    assert records[0] == "101 021000021" + "1234567890" + "261214" + "0930" + "A094101" + "JPMORGAN CHASE".ljust(23) + "NORTHBRIDGE FOR ECORP".ljust(23) + "ABC123AB"
    assert records[1][50:53] == "CCD" and records[1][69:75] == "261215", "the effective date is the day asked for"


def test_the_entry_carries_the_routing_the_account_the_cents_and_the_reference_both_ways():
    [entry] = nacha_check.read(file(pay(1, "1234.56", account="011-401-533:000123456789")))

    assert (entry.transaction_code, entry.routing, entry.account, entry.cents) == ("22", "011401533", "000123456789", 123456)
    assert entry.identification == "ABC123ABC123001", "the entry's own identification is the run's reference without its hyphen: 15 characters"
    assert entry.addenda == ["INV-0110 ABC123ABC123-001"], "the addenda keeps the invoice number and the reference as the bank will print them"
    assert entry.trace == "021000020000001"


@pytest.mark.parametrize("count", [1, 2, 3, 4, 8, 9, 12])
def test_the_file_is_a_whole_number_of_blocks_whatever_the_number_of_payments(count):
    text = file(*(pay(n, f"{n}00.10", account=("011401533:" if n % 2 else "121000248:") + f"{n:06d}") for n in range(1, count + 1)))

    assert nacha_check.problems(text) == []
    assert len(text.splitlines()) % 10 == 0 and len(nacha_check.read(text)) == count


def test_the_totals_the_hash_and_the_counts_are_the_sums_of_the_entries():
    text = file(pay(1, "900.00", "011401533:111"), pay(2, "1234.56", "121000248:222"), pay(3, "0.01", "322271627:333"))
    batch_control = next(r for r in text.splitlines() if r[0] == "8")
    file_control = next(r for r in text.splitlines() if r[0] == "9" and r[1] != "9")

    assert batch_control[4:10] == "000006", "three entries and three addenda"
    assert batch_control[10:20] == f"{1140153 + 12100024 + 32227162:010d}", "the hash is the sum of the eight-digit routing numbers"
    assert batch_control[20:32] == "000000000000" and batch_control[32:44] == "000000213457", "credits only: 900.00 + 1234.56 + 0.01 in cents"
    assert file_control[1:7] == "000001" and file_control[7:13] == "000001" and file_control[13:21] == "00000006"


def test_the_entry_hash_keeps_only_its_last_ten_digits():
    text = file(*(pay(n, "1.00", "322271627:" + str(n)) for n in range(1, 401)))  # 400 x 32227162 = 12,890,864,800: ten digits are not enough

    assert nacha_check.problems(text) == []
    assert next(r for r in text.splitlines() if r[0] == "8")[10:20] == "2890864800"


def test_text_is_folded_to_printable_capitals_and_cut_to_its_field():
    [entry] = nacha_check.read(file(pay(1, payee="Müller & Söhne – Maschinenbau GmbH (Zürich) 2026"), name="Zoë's Büro"))

    assert entry.name == "MULLER & SOHNE MASCHIN", "accents folded, the dash dropped, one space, cut to 22 characters"


def test_the_same_payments_are_the_same_bytes():
    assert file(pay(1), pay(2)) == file(pay(1), pay(2))


@pytest.mark.parametrize(
    "line",
    [
        pay(1, currency="EUR"),
        pay(1, account="DE89370400440532013000"),
        pay(1, account="011401534:123"),  # the routing number's check digit fails
        pay(1, ref="not-a-reference"),
        pay(1, amount="0.00"),
        pay(1, amount="100000000.00"),
        pay(1, amount="10.005"),
    ],
)
def test_a_line_the_file_cannot_carry_is_refused_and_never_written_shortened(line):
    with pytest.raises(ValueError):
        file(line)


def test_a_file_with_no_payment_is_not_written():
    with pytest.raises(ValueError, match="no payment"):
        file()


def test_the_largest_amount_an_entry_holds_is_written_whole():
    [entry] = nacha_check.read(file(pay(1, "99999999.99")))

    assert entry.cents == 9_999_999_999


class TestTheBanksSetting:
    def test_the_routing_the_company_identification_and_the_banks_name_are_read(self):
        assert parse_ach_origin(" 021000021 : 1234567890 : JPMorgan Chase ") == AchOrigin("021000021", "1234567890", "JPMorgan Chase")
        assert parse_ach_origin("021000021:12345ABCDE:Chase").company_id == "12345ABCDE"

    def test_nothing_set_is_no_ach_file(self):
        assert parse_ach_origin("") is None and parse_ach_origin("   ") is None

    @pytest.mark.parametrize(
        ("raw", "says"),
        [("021000022:1234567890:Chase", "first part"), ("02100002:1234567890:Chase", "first part"), ("021000021:123:Chase", "second part"), ("021000021:1234567890:", "third part"), ("021000021:1234567890:银行", "third part"), ("021000021", "second part")],
    )
    def test_a_wrong_part_is_named_and_the_value_is_never_printed(self, raw, says):
        with pytest.raises(ValueError, match=says) as raised:
            parse_ach_origin(raw)
        assert "FINANCE_ACH_ORIGIN" in str(raised.value) and "0210000" not in str(raised.value) and "1234567890" not in str(raised.value)


class TestTheValidatorCatchesAWrongFile:
    """A check that cannot fail is not one: each of these is a real way for a writer to be wrong."""

    GOOD = file(pay(1), pay(2, account="121000248:55"))

    def _change(self, at: int, start: int, replacement: str) -> str:
        records = self.GOOD.splitlines()
        records[at] = records[at][:start] + replacement + records[at][start + len(replacement) :]
        return "\n".join(records) + "\n"

    def test_the_good_file_is_good(self):
        assert nacha_check.problems(self.GOOD) == []

    def test_a_record_of_the_wrong_width(self):
        assert any("not 94" in p for p in nacha_check.problems(self.GOOD.replace("\n", " \n", 1)))

    def test_a_missing_filler_record(self):
        assert any("blocks of ten" in p for p in nacha_check.problems("\n".join(self.GOOD.splitlines()[:-1]) + "\n"))

    def test_a_wrong_entry_hash(self):
        assert any("entry hash" in p for p in nacha_check.problems(self._change(-6, 10, "0000000001")))

    def test_a_wrong_credit_total(self):
        assert any("credit totals" in p for p in nacha_check.problems(self._change(-6, 32, "000000000001")))

    def test_a_routing_number_whose_check_digit_fails(self):
        assert any("check digit" in p for p in nacha_check.problems(self._change(2, 11, "9")))

    def test_an_addenda_not_tied_to_its_entry(self):
        assert any("addenda" in p for p in nacha_check.problems(self._change(3, 87, "0000009")))
