"""The file that leaves the finance module (`app/domains/finance/export.py`): its columns, their amounts in each currency's own decimals, and a spreadsheet's formulas kept out of them."""
import csv
import io
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.domains.finance.export import (
    HOLDS_HEADER,
    HoldRow,
    amount_text,
    holds_csv,
    safe_cell,
)

AT = datetime(2026, 12, 11, 9, 30, tzinfo=UTC)


@pytest.mark.parametrize("text", ["=1+1", "+44 20 7946 0958", "-cmd|' /C calc'!A0", "@SUM(A1)", "\tTAB", "\rCR"])
def test_a_cell_a_spreadsheet_would_run_is_written_as_text(text):
    assert safe_cell(text) == "'" + text


@pytest.mark.parametrize("text", ["Acme Corp", "ERP-12", "", "a=b", "1,000"])
def test_an_ordinary_cell_is_left_alone(text):
    assert safe_cell(text) == text


@pytest.mark.parametrize(("amount", "currency", "text"), [(Decimal("1180"), "USD", "1180.00"), (Decimal("5000"), "JPY", "5000"), (Decimal("1234567.5"), "EUR", "1234567.50"), (Decimal("1"), "XXX", "1.00")])
def test_amounts_have_the_currencys_own_decimals_and_no_thousands_separator(amount, currency, text):
    assert amount_text(amount, currency) == text


def test_the_holds_file_has_its_columns_and_keeps_a_hostile_vendor_name_as_text():
    row = HoldRow(4, "ERP-9", "INV-9", "=HYPERLINK(\"http://evil\")", Decimal("250.00"), "USD", "bank_details_changed", "mail:VB-1", "controller", AT)

    [header, line] = list(csv.reader(io.StringIO(holds_csv([row]))))

    assert tuple(header) == HOLDS_HEADER
    assert line == ["ERP-9", "INV-9", "'=HYPERLINK(\"http://evil\")", "250.00", "USD", "bank_details_changed", "mail:VB-1", "controller", "4", "2026-12-11T09:30:00+00:00"]


def test_an_empty_holds_file_is_just_the_header_so_a_run_can_tell_nothing_is_held_from_a_file_that_failed_to_arrive():
    assert holds_csv([]) == ",".join(HOLDS_HEADER) + "\n"

