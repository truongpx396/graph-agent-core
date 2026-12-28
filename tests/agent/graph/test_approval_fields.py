"""An approval card lays out what a call carries as labelled rows (`ApprovalItem.fields`), not as one run-on line (docs/CHANNEL_PATTERNS.md 173).

The effect was one flattened line of at most 400 characters, so a mail run's "log an incident" arrived as a wall of sentences cut off mid-word, and a person asked to approve it could
not see what it said. The sentence is kept (a channel without a card and an older client show it); the rows are added for the tools that carry free text, scrubbed and bounded like the
rest of the card, keeping the lines the writer chose."""
import pytest

from app.agent.graph.tool_display import (
    FIELD_VALUE_CHARS,
    MAX_FIELDS,
    approval_items,
    bounded_lines,
)
from app.domains.registry import DOMAINS
from app.ports.outbound.domains import Effect, ToolDisplay

OPS_DISPLAY = DOMAINS["ops"][1].tool_display()
OPS_TIERS = DOMAINS["ops"][1].tool_capabilities()
DETAIL = "Mail reference: mp1a2b.\nSender reports: 502 on checkout since 09:10 UTC.\n\n\nSimilar reports: 1 other message in the last 24 hours."


def items(name, args, display=OPS_DISPLAY, tiers=OPS_TIERS):
    return approval_items([{"id": "c1", "name": name, "args": args, "type": "tool_call"}], tiers, display)


def test_a_logged_incident_is_laid_out_as_the_incident_and_its_details_with_the_lines_the_writer_chose():
    (item,) = items("log_incident", {"summary": "Checkout API 502s", "detail": DETAIL})

    assert item["fields"] == [
        {"label": "Incident", "value": "Checkout API 502s"},
        {"label": "Details", "value": "Mail reference: mp1a2b.\nSender reports: 502 on checkout since 09:10 UTC.\nSimilar reports: 1 other message in the last 24 hours."},
    ]
    assert item["effect"].startswith('Records the incident "Checkout API 502s": Mail reference: mp1a2b. Sender reports'), "the one-line sentence stays, for a channel with no card"


def test_a_post_to_a_team_channel_shows_its_message_in_full_where_the_sentence_would_have_been_cut():
    message = "Urgent outage report received from Northwind Retail. " * 12  # 600+ characters: past the sentence's 400, inside a row's 800
    (item,) = items("post_to_team_channel", {"channel": "ops-alerts", "message": message})

    assert item["effect"].endswith("…") and len(item["effect"]) == 400
    assert item["fields"] == [{"label": "Message", "value": " ".join(message.split())}]
    assert item["target"] == "ops-alerts" and item["visible_to"] == "Everyone in the channel"


def test_a_tool_with_no_rows_is_shown_as_it_always_was():
    (item,) = items("fetch_metrics_summary", {})

    assert "fields" not in item and item["effect"]


def test_a_row_is_cut_at_its_limit_and_a_card_has_at_most_so_many_rows():
    many = ToolDisplay("Do it", describe=lambda args: Effect("Does it", fields=tuple((f"Part {n}", "x" * (FIELD_VALUE_CHARS + 50)) for n in range(MAX_FIELDS + 3))))

    (item,) = items("do_it", {}, {"do_it": many}, {"do_it": "mutating"})

    assert len(item["fields"]) == MAX_FIELDS
    assert all(row["value"] == "x" * (FIELD_VALUE_CHARS - 1) + "…\n[51 more characters are not shown here]" for row in item["fields"])


def test_what_a_row_says_is_scrubbed_like_the_rest_of_the_card():
    (item,) = items("log_incident", {"summary": "Leak", "detail": "The key sk-abcdefghijklmnop1234 was pasted\npassword: hunter2"})

    detail = item["fields"][1]["value"]
    assert "sk-abcdefghijklmnop1234" not in detail and "hunter2" not in detail and detail.count("[REDACTED]") == 2
    assert detail.count("\n") == 1, "the line break survives the scrubbing"


@pytest.mark.parametrize(
    ("text", "limit", "expected"),
    [
        ("  a   b  \n\n  c ", 50, "a b\nc"),
        ("one\r\ntwo", 50, "one\ntwo"),
        ("", 10, ""),
        ("x" * 30, 10, "x" * 9 + "…"),
        ("abc def ghi", 8, "abc def…"),
    ],
)
def test_bounded_lines_folds_spaces_within_a_line_drops_blank_lines_and_cuts_with_an_ellipsis(text, limit, expected):
    assert bounded_lines(text, limit) == expected


@pytest.mark.parametrize("domain", sorted(DOMAINS))
def test_every_row_a_tool_defines_copes_with_arguments_that_are_missing(domain):
    """The pause happens before the tool validates its arguments, so any of them may be absent: a row then says `?`, never fails the pause."""
    for name, entry in DOMAINS[domain][1].tool_display().items():
        if entry.describe is not None:
            rows = entry.describe({}).fields
            assert all(isinstance(label, str) and label and isinstance(value, str) and value for label, value in rows), name


def test_the_tools_that_carry_free_text_say_so_in_rows():
    carrying = {
        domain: sorted(name for name, entry in DOMAINS[domain][1].tool_display().items() if entry.describe is not None and entry.describe({}).fields)
        for domain in ("ops", "support", "sales")
    }

    assert carrying == {
        "ops": ["log_incident", "post_to_team_channel", "resolve_incident"],
        "support": ["add_ticket_comment", "create_ticket", "escalate_to_human"],
        "sales": ["handoff_to_human", "log_lead_interaction", "schedule_followup"],
    }
