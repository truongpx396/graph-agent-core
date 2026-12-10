"""How a person is told about the support domain's own tools (`ToolDisplay`, specs/025). Nothing here can be taken back: the domain has no tool that
deletes a ticket or a comment, or that undoes an escalation."""
from collections.abc import Mapping
from typing import Any

from app.agent.tools.display import arg, matched, numbered, quoted, site
from app.domains.shared.display import page_fetch
from app.ports.outbound.domains import Effect, ToolDisplay

_QUEUE, _TEAM = "Support queue", "Support team"


def _new_ticket(args: Mapping[str, Any]) -> Effect:
    also = f", and escalates it to a person: {arg(args, 'escalation_reason')}" if args.get("escalation_reason") else ""
    rows: tuple[tuple[str, str], ...] = (("Subject", arg(args, "subject")), ("Priority", arg(args, "priority")))
    if args.get("escalation_reason"):
        rows += (("Escalate to a person because", arg(args, "escalation_reason")),)
    return Effect(f'Opens ticket "{arg(args, "subject")}" at {arg(args, "priority")} priority{also}', target=_QUEUE, visible_to=_TEAM, fields=rows)


# How an answer says a ticket was opened. The same words for both tools that do it (`create_ticket` for the team, `open_ticket` for a customer's own agent).
_TICKET_CLAIMS = (r"\b(?:created|opened|filed|raised)\s+(?:an?\s+|the\s+|your\s+|this\s+)?(?:new\s+|support\s+)*ticket\b", r"\bticket\s+#?\d+\s+(?:was\s+|has been\s+)?(?:created|opened|filed)\b")

TOOL_DISPLAY: dict[str, ToolDisplay] = {
    "create_ticket": ToolDisplay(
        "Create a support ticket",
        describe=_new_ticket,
        summarize=matched(r"^Ticket #(\d+) opened", "Ticket #{} created"),
        subject=quoted("subject"),
        claims=_TICKET_CLAIMS,
    ),
    "escalate_to_human": ToolDisplay(
        "Escalate a ticket to a person",
        describe=lambda args: Effect(
            f"Escalates ticket #{arg(args, 'ticket_id')}: {arg(args, 'reason')}",
            target=_QUEUE,
            visible_to=_TEAM,
            fields=(("Ticket", f"#{arg(args, 'ticket_id')}"), ("Reason", arg(args, "reason"))),
        ),
        summarize=matched(r"^Ticket #(\d+) escalated", "Ticket #{} escalated"),
        subject=numbered("ticket_id"),
        claims=(r"\bescalated\s+(?:the\s+|this\s+|that\s+)?(?:ticket|issue|case|request)\b", r"\bticket\s+#?\d+\s+(?:was\s+|has been\s+)?escalated\b"),
    ),
    "add_ticket_comment": ToolDisplay(
        "Add a comment to a ticket",
        describe=lambda args: Effect(
            f'Adds to ticket #{arg(args, "ticket_id")}: "{arg(args, "comment")}"',
            target=_QUEUE,
            visible_to=_TEAM,
            fields=(("Ticket", f"#{arg(args, 'ticket_id')}"), ("Comment", arg(args, "comment"))),
        ),
        summarize=matched(r"^Added your follow-up to ticket #(\d+)", "Comment added to ticket #{}"),
        subject=numbered("ticket_id"),
        claims=(r"\b(?:added|left|posted)\s+(?:an?\s+|the\s+|your\s+)?(?:follow-?up\s+)?(?:comment|note)\b",),
    ),
    "open_ticket": ToolDisplay(
        "Open a support ticket",
        describe=lambda args: Effect(f'Opens ticket "{arg(args, "subject")}" for the support team to follow up', target=_QUEUE, visible_to=_TEAM),
        summarize=matched(r"^Ticket #(\d+) opened", "Ticket #{} created"),
        subject=quoted("subject"),
        claims=_TICKET_CLAIMS,
    ),
    "fetch_external_reference": ToolDisplay("Read an outside web page", describe=page_fetch, subject=site("url")),
    "check_ticket_status": ToolDisplay("Check a ticket", subject=numbered("ticket_id")),
    "list_my_tickets": ToolDisplay("List your tickets"),
    "list_team_tickets": ToolDisplay("List the team's tickets"),
}
