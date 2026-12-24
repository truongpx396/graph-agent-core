"""How a person (and so a model) names an invoice and a day, read in code. Pure: no store and no clock (the caller passes today).

Found live, walking docs/DEMO.md on the hosted model: every tool prints an invoice as `INV-5001 (B-5001)`, the number first and the ledger's id in parentheses, and a tool's argument said "exactly as a
tool printed it". The model passed `INV-5001`, the write was approved and then refused ("There is no invoice INV-5001"), and the approver was asked a second time. A day written "15 December" got
the year the model liked (2024), so the run found nothing. The model is not made to be exact: the tool takes the reference either way and says which invoice or day it understood.
"""
import re
from collections.abc import Iterable
from datetime import date

from app.domains.finance.rules.reconciliation import Invoice

SHOWN = 5  # the candidates a refusal names: enough for a person to pick, never a page
_ID_HINT = "An invoice id is the one in parentheses after the number, like B-5001."


def resolve_invoice(invoices: Iterable[Invoice], ref: str) -> tuple[Invoice | None, str | None]:
    """`(invoice, None)` when `ref` names exactly one invoice: its id (exactly, then ignoring case), else its number (the same way). `(None, why)` otherwise, with why in words for the model:
    a number two invoices share is never guessed between."""
    wanted = ref.strip()
    known = list(invoices)
    for same in (str, str.casefold):  # exactly, then ignoring case
        by_id = [i for i in known if same(i.id) == same(wanted)]
        if by_id:
            return by_id[0], None  # an id is unique in the tenant
        by_number = [i for i in known if i.number.strip() and same(i.number.strip()) == same(wanted)]
        if len(by_number) == 1:
            return by_number[0], None
        if by_number:
            named = ", ".join(f"{i.id} ({i.vendor})" for i in by_number[:SHOWN])
            return None, f"{wanted} is the number of {len(by_number)} invoices: {named}. Name one by its id. {_ID_HINT}"
    return None, f"There is no invoice {wanted} in this tenant's ledger. {_ID_HINT}"


_MONTH_DAY = re.compile(r"^(\d{1,2})-(\d{1,2})$")


def resolve_day(text: str, today: date) -> date:
    """A day written `YYYY-MM-DD`, or `MM-DD` for one named with no year ("15 December" is `12-15`): that one is the day of that name nearest to `today`, so a person who says "due by 15 December"
    on 16 December 2026 means 2026-12-15 and one who says "3 January" on the same day means 2027-01-03. Raises `ValueError` for anything else."""
    wanted = text.strip()
    match = _MONTH_DAY.fullmatch(wanted)
    if match is None:
        return date.fromisoformat(wanted)
    month, day = int(match.group(1)), int(match.group(2))
    candidates = []
    for year in (today.year - 1, today.year, today.year + 1):
        try:
            candidates.append(date(year, month, day))
        except ValueError:  # 29 February in a year that has none
            continue
    if not candidates:
        raise ValueError(f"{wanted} is not a day")
    return min(candidates, key=lambda candidate: (abs(candidate - today), candidate > today))


def a_day(text: str) -> bool:
    """Whether `text` is a day `resolve_day` reads (the argument check: today is not needed to know the shape is right)."""
    try:
        resolve_day(text, date(2000, 1, 1))
    except ValueError:
        return False
    return True
