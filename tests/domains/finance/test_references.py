"""How an invoice and a day are named (app/domains/finance/references.py). Found walking docs/DEMO.md on the hosted model: tools print `INV-5001 (B-5001)`, and the model passed the number where the id
was wanted (the approved hold was refused, and the approver asked again); a day written "15 December" got the year 2024, and the run found nothing."""
from datetime import date
from decimal import Decimal

import pytest

from app.domains.finance.references import a_day, resolve_day, resolve_invoice
from app.domains.finance.rules.reconciliation import Invoice


def bill(id_: str, number: str, vendor: str = "PayStream") -> Invoice:
    return Invoice(id=id_, vendor=vendor, number=number, amount=Decimal("10.00"), currency="EUR")


BOOKS = [bill("B-5001", "INV-5001"), bill("B-5002", "INV-5002"), bill("B-5003", "5001"), bill("B-4410", "", "Hollis Freight")]


@pytest.mark.parametrize(
    ("named", "id_"),
    [("B-5001", "B-5001"), ("INV-5001", "B-5001"), ("5001", "B-5003"), (" inv-5002 ", "B-5002"), ("b-5003", "B-5003")],
)
def test_an_invoice_is_found_by_its_id_or_by_its_number_whichever_the_model_took_from_the_row(named, id_):
    invoice, why = resolve_invoice(BOOKS, named)

    assert invoice is not None and invoice.id == id_ and why is None


def test_a_number_two_invoices_share_is_never_guessed_between_and_the_refusal_names_the_ids_to_pick_from():
    books = [*BOOKS, bill("B-9001", "INV-5001", "Marlowe Print")]

    invoice, why = resolve_invoice(books, "INV-5001")

    assert invoice is None and why is not None
    assert "B-5001 (PayStream)" in why and "B-9001 (Marlowe Print)" in why and "like B-5001" in why


def test_an_id_wins_over_a_number_that_happens_to_look_like_it():
    books = [bill("B-1", "B-2"), bill("B-2", "X-2")]

    assert resolve_invoice(books, "B-2")[0] == books[1]


def test_a_reference_that_names_nothing_or_is_empty_is_refused_with_how_an_id_looks_and_never_finds_the_bill_that_has_no_number():
    for named in ("INV-9999", ""):
        invoice, why = resolve_invoice(BOOKS, named)

        assert invoice is None and why is not None and "no invoice" in why and "like B-5001" in why


TODAY = date(2026, 12, 16)


@pytest.mark.parametrize(
    ("text", "day"),
    [
        ("2026-12-15", date(2026, 12, 15)),
        ("2024-12-15", date(2024, 12, 15)),  # a year the person wrote is theirs, not a thing to correct
        ("12-15", date(2026, 12, 15)),  # "due by 15 December", asked the day after
        ("01-03", date(2027, 1, 3)),  # "3 January": the coming one, 18 days away, not the one 347 days ago
        ("11-30", date(2026, 11, 30)),
        ("6-1", date(2027, 6, 1)),  # 167 days ahead beats 198 days back
    ],
)
def test_a_day_with_no_year_is_the_day_of_that_name_nearest_to_today_and_one_with_a_year_is_taken_as_written(text, day):
    assert resolve_day(text, TODAY) == day


def test_29_february_is_the_one_that_exists_and_a_day_that_never_does_is_refused():
    assert resolve_day("02-29", date(2027, 3, 1)) == date(2028, 2, 29)
    with pytest.raises(ValueError):
        resolve_day("02-30", TODAY)
    with pytest.raises(ValueError):
        resolve_day("15 December", TODAY)


@pytest.mark.parametrize(("text", "ok"), [("2026-12-15", True), ("12-15", True), ("15 December", False), ("13-40", False), ("", False)])
def test_the_argument_check_accepts_the_two_shapes_and_nothing_else(text, ok):
    assert a_day(text) is ok
