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
from collections.abc import Iterable

from app.adapters.inbound.api.schemas import RunMail
from app.core.config import settings
from app.core.scrubbing import scrub
from app.core.security import SecurityCtx, roles_of
from app.core.session_access import AccessRules
from app.core.system_runs import THREAD_PREFIX, TITLE_JOINER, StartRules, valid_ref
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


def trace_url(base: str, trace_id: str) -> str | None:
    """A link to a run's trace in Langfuse, or None: `base` is the operator's `LANGFUSE_PUBLIC_URL` (where a browser reaches it), and only an http(s) one makes a link.
    `<base>/trace/<id>` is Langfuse's own short form, which redirects to the trace's project."""
    base = base.strip().rstrip("/")
    return f"{base}/trace/{trace_id}" if base.startswith(("http://", "https://")) else None


async def mail_subjects(ctx: SecurityCtx, runs: Iterable[tuple[str, str, str]]) -> dict[str, str]:
    """The subject of the mail each system run in a list is about, by thread id, for the lists that name a run (the System runs list, Needs you; docs/CHANNEL_PATTERNS.md 178).

    `runs` is `(thread_id, title, domain)`. A run's title is `playbook · reference` (`title_for`), so the reference is read from it, and only a conversation whose id is one the
    system-run route derives is looked at: a person's own chat is titled by what they typed. The rule is the card's: only a caller `may_work_team_mail` in the run's domain,
    one read for the tenant, the tenant filtered in the statement, each subject cleaned to one line as the card's is. A run that is not a stored message, one the caller
    may not read the mail of, and a store that cannot be read are all absent from the answer: the list shows the reference, as it did, and still loads."""
    rules, access = StartRules.from_settings(settings), AccessRules.from_settings(settings)
    roles = roles_of(ctx)
    allowed: dict[str, bool] = {}
    wanted: dict[str, str] = {}  # thread id -> reference
    for thread_id, title, domain in runs:
        _, joiner, reference = title.partition(TITLE_JOINER)
        if not thread_id.startswith(THREAD_PREFIX) or not joiner or not valid_ref(reference):
            continue
        if domain not in allowed:
            allowed[domain] = rules.may_work_team_mail(domain, roles, access)
        if allowed[domain]:
            wanted[thread_id] = reference
    if not wanted:
        return {}
    try:
        found = await mail.mail_store.get().subjects(ctx["tenant"], sorted(set(wanted.values())))
    except Exception as exc:  # noqa: BLE001 - a list that names a run by its reference is a small loss; a list that will not load is not
        logger.warning("run_subjects_unread", extra={"error_class": type(exc).__name__})
        return {}
    return {thread_id: one_line(scrub(found[reference]), SUBJECT_LIMIT) for thread_id, reference in wanted.items() if found.get(reference, "").strip()}
