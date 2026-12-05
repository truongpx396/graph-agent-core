"""How a notice that leaves the app (the team channel, a Slack connector: specs/029) names the person who caused it and points back (docs/CHANNEL_PATTERNS.md 138).

A notice is read by people who are not in the conversation, in a channel the app does not control, so it names a person the way they would: by name, with a short form of the
id after it so two people called Priya stay apart and the id still finds the person in the audit trail. Both helpers are plain text; Slack's own escaping is the Slack
adapter's (`app/adapters/outbound/notify/slack.py`)."""
import re

from app.core.config import PUBLIC_WEB_URL
from app.core.security import SecurityCtx, clean_display_name

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)


def person_label(ctx: SecurityCtx) -> str:
    """"Priya Natarajan (2b34e858)": the display name the front door vouched for, then the start of the id when the id is a UUID (the whole of any other id: it is short and
    already readable). The id alone when there is no name, as a notice has always said it."""
    principal = ctx["principal"]
    name = clean_display_name((ctx.get("claims") or {}).get("name"))
    if not name or name == principal:
        return principal
    return f"{name} ({principal[:8] if _UUID.fullmatch(principal) else principal})"


def open_link() -> str:
    """A final line that sends the reader to the web client, or "" when `PUBLIC_WEB_URL` is not set. It opens the app, not the record the notice is about: this app has no page
    for one ticket or one lead yet."""
    return f"\nOpen the assistant: {PUBLIC_WEB_URL}" if PUBLIC_WEB_URL else ""
