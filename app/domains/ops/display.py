"""How a person is told about the ops domain's own tools (`ToolDisplay`, specs/025)."""
from app.agent.tools.display import about, arg, matched, numbered, quoted, site
from app.domains.ops.verdict import WORDS
from app.domains.shared.display import page_fetch
from app.ports.outbound.domains import Effect, ToolDisplay

_LOG, _TEAM = "Incident log", "Operations team"

TOOL_DISPLAY: dict[str, ToolDisplay] = {
    "post_to_team_channel": ToolDisplay(
        "Post to a team channel",
        describe=lambda args: Effect(
            f'Posts: "{arg(args, "message")}"', target=arg(args, "channel"), visible_to="Everyone in the channel", fields=(("Message", arg(args, "message")),)
        ),
        subject=about("channel"),
        claims=(r"\b(?:posted|sent)\s+(?:an?\s+|the\s+)?(?:alert|message|update|note|notice)\b", r"\b(?:alert|message|update|notice)\s+(?:was\s+|has been\s+)?posted\b"),
    ),
    "log_incident": ToolDisplay(
        "Log an incident",
        describe=lambda args: Effect(
            f'Records the incident "{arg(args, "summary")}": {arg(args, "detail")}',
            target=_LOG,
            visible_to=_TEAM,
            fields=(("Incident", arg(args, "summary")), ("Details", arg(args, "detail"))),
        ),
        summarize=matched(r"^Incident #(\d+) logged", "Incident #{} logged"),
        subject=quoted("summary"),
        claims=(r"\blogged\s+(?:an?\s+|the\s+)?(?:new\s+)?incident\b", r"\bincident\s+#?\d+\s+(?:was\s+|has been\s+)?logged\b"),
    ),
    "resolve_incident": ToolDisplay(
        "Resolve an incident",
        describe=lambda args: Effect(
            f"Marks incident #{arg(args, 'incident_id')} resolved: {arg(args, 'resolution')}",
            target=_LOG,
            visible_to=_TEAM,
            fields=(("Incident", f"#{arg(args, 'incident_id')}"), ("Resolution", arg(args, "resolution"))),
        ),
        summarize=matched(r"^Incident #(\d+) resolved", "Incident #{} resolved"),
        subject=numbered("incident_id"),
        claims=(r"\bresolved\s+(?:the\s+)?incident\b", r"\bincident\s+#?\d+\s+(?:was\s+|has been\s+)?resolved\b"),
    ),
    "check_vendor_status_page": ToolDisplay("Check a vendor's status page", describe=page_fetch, subject=site("url")),
    "fetch_metrics_summary": ToolDisplay("Read the system metrics"),
    # What the run decided, on its own row of the playbook board: a person sees the verdict beside the writes it allows.
    "record_verdict": ToolDisplay("Record the verdict", subject=lambda args: WORDS.get(arg(args, "verdict"))),
    "list_recent_incidents": ToolDisplay("List recent incidents", subject=about("status")),
    # The weekly mailbox review's three reads (specs/033): counts and addresses from the team's own stored mail, nothing written or sent.
    "mail_week_overview": ToolDisplay("Review the week's mail"),
    "list_repeat_senders": ToolDisplay("List repeat senders"),
    "mail_sender_history": ToolDisplay("Look up a sender", subject=about("sender")),
}
