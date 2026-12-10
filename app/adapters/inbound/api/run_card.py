"""What the API adds to a system run's opening: the mail the run is about (specs/034, Part 7, docs/CHANNEL_PATTERNS.md 173).

The run's `reference` is an opaque id the pipeline chose, and nothing the sender wrote travels in the run's own parts (that is on purpose: `app/core/system_runs.py`). A person
looking at the run cannot tell one mail from another by an id, so for a person who may read the team's mail the card is completed here, at the moment it is read, from the
stored message: its subject, the sender's address and when it came. Nothing is added to the run, to its prompt or to any notice.

- WHO: the rule `read_mail` applies, `StartRules.may_work_team_mail` on the roles the front door verified: the runner and the domain's approvers. A reader of a shared
  conversation, or anyone else of the tenant, gets the card without it. Default-deny: with no role named, nobody.
- THE TENANT: `MailStore.item` filters on it inside the statement, so another tenant's id reads as no mail, like an id that never existed.
- THE TEXT: written by whoever sent the mail. It is cleaned to one line of printable characters, cut short, and put in a field a client shows as text; it is never part of
  anything the agent reads or a notice sends.
"""
import logging
import unicodedata

from app.adapters.inbound.api.schemas import RunMail
from app.core.config import settings
from app.core.scrubbing import scrub
from app.core.security import SecurityCtx, roles_of
from app.core.session_access import AccessRules
from app.core.system_runs import StartRules, valid_ref
from app.ports.outbound import mail

logger = logging.getLogger(__name__)

SUBJECT_LIMIT = 200
SENDER_LIMIT = 254  # the longest an address can be

# Control, format (the zero-width and the left-to-right and right-to-left overrides a subject can use to make text read otherwise than it is), surrogate and private-use characters.
_DROPPED = frozenset({"Cc", "Cf", "Cs", "Co"})
_SPACES = frozenset({"Zl", "Zp"})


def one_line(text: str, limit: int) -> str:
    """`text` as a person would see it on one line: spaces for the separators, nothing for the invisible, runs of space folded, cut to `limit` with an ellipsis."""
    shown = "".join(" " if unicodedata.category(ch) in _SPACES or ch in "\t\n\r" else ch for ch in text if unicodedata.category(ch) not in _DROPPED or ch in "\t\n\r")
    shown = " ".join(shown.split())
    return shown if len(shown) <= limit else shown[: limit - 1].rstrip() + "…"


async def mail_of_run(ctx: SecurityCtx, domain: str, reference: str) -> RunMail | None:
    """The mail a run's item is, or None: the caller may not read the team's mail, the item is not a stored message of this tenant, or the store could not be read
    (the conversation must still open)."""
    if not valid_ref(reference):
        return None
    if not StartRules.from_settings(settings).may_work_team_mail(domain, roles_of(ctx), AccessRules.from_settings(settings)):
        return None
    try:
        item = await mail.mail_store.get().item(ctx["tenant"], reference)
    except Exception as exc:  # noqa: BLE001 - a card shown without the mail is a small loss; a conversation that will not open is not
        logger.warning("run_mail_unread", extra={"error_class": type(exc).__name__})
        return None
    if item is None:
        return None
    return RunMail(subject=one_line(scrub(item.subject), SUBJECT_LIMIT), sender=one_line(item.sender, SENDER_LIMIT), received_at=item.received_at)
