"""The evidence record of a hold, over the in-memory stores (app/domains/finance/hold_evidence.py, docs/TOOL_PATTERNS.md 196): read from the hold, the invoice, the email, the contacts and the
calls; written as lines, a CSV and a page; and offered to the agent as a read-only tool. The decision itself is `rules/test_hold_evidence.py`."""
import csv
import io
from datetime import UTC, datetime, timedelta

from app.core.tool_runtime import NO_CTX_REFUSAL
from app.domains.finance import usecases
from app.domains.finance.action_tools import (
    ACTION_TOOL_CAPABILITIES,
    _hold_evidence_impl,
    get_hold_evidence,
)
from app.domains.finance.hold_evidence import CSV_HEADER, records_for
from tests.domains.finance.conftest import EMAIL_AT, confirm_by_phone

CTX = {"tenant": "ecorp", "principal": "controller", "claims": {}}
NOW = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)


async def held_called_and_released() -> None:
    await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-hold", "VB-1")
    await confirm_by_phone(by="maya")
    out = await usecases.release_hold("ecorp", "sam", "ERP-9", "the vendor confirmed by phone")
    assert out.status == "released", out.why


def rows(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text)))


async def test_a_hold_that_was_called_and_lifted_still_has_its_whole_story_after_it_is_lifted(phoned, actions):
    await held_called_and_released()

    [record] = await records_for("ecorp", "ERP-9")

    assert [e.kind for e in record.events] == ["email_received", "hold_proposed", "callback", "hold_released"]
    assert record.verdict.startswith("RELEASED after a callback by maya") and "released by sam" in record.verdict and "the vendor confirmed by phone" in record.verdict
    assert record.facts.vendor == "umbrella" and record.facts.mail_received == EMAIL_AT and record.numbers_on_file == ("5550100 (on file since the first load of vendors)",)


async def test_two_holds_on_one_invoice_are_two_records_oldest_first(phoned, actions):
    await held_called_and_released()
    await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-hold-2", "VB-1")

    records = await records_for("ecorp", "ERP-9")

    assert [r.released for r in records] == [True, False] and records[0].facts.hold_id < records[1].facts.hold_id


async def test_an_invoice_that_was_never_held_has_no_record_and_another_tenants_hold_is_not_seen(phoned, actions):
    await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-hold", "VB-1")

    assert await usecases.hold_evidence("ecorp", "ERP-1", "text", NOW) is None
    assert await usecases.hold_evidence("other", "ERP-9", "csv", NOW) is None


async def test_the_csv_has_one_row_per_event_and_a_verdict_row_and_a_cell_a_spreadsheet_would_run_is_written_as_text(phoned, actions, mailbox):
    mailbox.seed("ecorp", "VB-1", category="vendor_bank_change", sender="=HYPERLINK(\"http://evil.example\")@umbrella.example", received_at=EMAIL_AT)
    await held_called_and_released()

    text = await usecases.hold_evidence("ecorp", "ERP-9", "csv", NOW)

    assert text is not None and text.splitlines()[0] == ",".join(CSV_HEADER)
    table = rows(text)
    assert [r["event"] for r in table] == ["email_received", "hold_proposed", "callback", "hold_released", "verdict"]
    assert {r["hold"] for r in table} == {table[0]["hold"]} and table[0]["vendor"] == "umbrella"
    assert table[0]["by"].startswith("'="), "the email's sender is someone else's text: a leading = is written as text"
    assert table[2]["by"] == "maya" and "5550100" in table[2]["detail"] and table[3]["by"] == "sam"
    assert table[-1]["detail"].startswith("RELEASED after a callback by maya")


async def test_the_page_escapes_what_other_people_wrote_and_carries_no_script_or_outside_file(phoned, actions, mailbox):
    mailbox.seed("ecorp", "VB-1", category="vendor_bank_change", sender="<script>alert(1)</script>@umbrella.example", received_at=EMAIL_AT)
    await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-hold", "VB-1")
    note = await usecases.record_callback("ecorp", "maya", "VB-1", "555-0100", '<img src=x onerror="steal()">', "tc-note", confirmed=True)
    assert note.status == "recorded"

    page = await usecases.hold_evidence("ecorp", "ERP-9", "html", NOW)

    assert page is not None and page.startswith("<!doctype html>")
    assert "<script" not in page and "<img" not in page, "markup typed by others is escaped, not carried"
    assert "&lt;script&gt;" in page and "&lt;img src=x onerror=&quot;steal()&quot;&gt;" in page
    assert "http://" not in page and "src=" not in page.replace("&lt;img src=x", ""), "no external file, no script"
    assert "Prepared 2026-12-14 09:30 UTC" in page and "no model wrote any of it" in page


async def test_a_hold_with_no_email_behind_it_still_has_a_page_and_no_numbers_line(ledger, actions, callbacks):
    await usecases.hold_payment("ecorp", "controller", "ERP-115", "likely_duplicate", "call-dup")

    page = await usecases.hold_evidence("ecorp", "ERP-115", "html", NOW)

    assert page is not None and "likely duplicate" in page and "Numbers a callback could go to" not in page


async def test_the_tool_is_read_only_frames_what_others_wrote_and_says_when_nothing_was_held(phoned, actions, mailbox):
    assert ACTION_TOOL_CAPABILITIES["get_hold_evidence"] == "read_only"
    mailbox.seed("ecorp", "VB-1", category="vendor_bank_change", sender="ann@umbrella.example", received_at=EMAIL_AT)
    await held_called_and_released()

    said = await _hold_evidence_impl("ERP-9", CTX)
    none = await _hold_evidence_impl("ERP-1", CTX)

    assert "Verdict: RELEASED after a callback by maya" in said and "<retrieved_document" in said, "the text from an email or from notes is inside the frame"
    assert "GET /v1/finance/holds/ERP-9/evidence" in said
    assert none.startswith("No hold was ever recorded on invoice ERP-1")


async def test_the_tool_refuses_without_a_context_and_reads_nothing(phoned, actions):
    out = await get_hold_evidence.ainvoke({"name": "get_hold_evidence", "args": {"invoice_id": "ERP-9"}, "id": "c", "type": "tool_call"}, config={"configurable": {}})

    assert NO_CTX_REFUSAL in str(out.content)


async def test_a_swapped_phone_shows_in_the_record_with_the_calls_that_did_not_count(phoned, actions):
    await phoned.import_contacts("ecorp", {"umbrella": [("phone", "5559999")]}, EMAIL_AT - timedelta(days=10))
    await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-hold", "VB-1")

    [record] = await records_for("ecorp", "ERP-9")

    assert "contact_replaced" in [e.kind for e in record.events]
    assert record.numbers_on_file == ("5550100 (on file since the first load of vendors)",), "the swapped number is not one to call"
