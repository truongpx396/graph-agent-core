"""The deterministic checks on a message (specs/033): facts about it that code can state without a model, each a named flag, and the risk they add up to.

Why code first: a classifier reads attacker-written text and a miss is silent, so what can be checked structurally is. None of this is a security boundary either (an attacker who
knows the list can avoid every flag); what it buys is that the cases the sender cannot easily avoid (an authentication failure, a link that goes somewhere else than it says, an
executable attached) take away autonomy and, together, stop the run. The boundary is the approval gate, which no flag opens.

Two kinds of flag, because of what each needs:
- `message_flags` need the whole message (its authentication results, its links, its attachments), which the stored row does not keep, so they are computed when it is fetched and
  stored with the row.
- `history_flags` need what the table already holds (a first-time sender, a spike from one domain) and are computed when the message is decided.
- `injection_text` is the ml-service prompt guard's verdict on the text (`app/core/moderation.py`); the pipeline asks it.

Pure: no I/O, no clock. The weights are named constants, held by tests, so a change to one is a visible decision.
"""
import re
from collections.abc import Iterable, Mapping, Sequence
from urllib.parse import urlsplit

from app.ports.outbound.mail import MailMessage, Risk, SenderHistory

AUTH_FAILED = "auth_failed"
REPLY_TO_DIFFERS = "reply_to_differs"
LOOKALIKE_SENDER = "lookalike_sender"
LINK_MISMATCH = "link_mismatch"
RISKY_ATTACHMENT = "risky_attachment"
FIRST_SENDER_PRESSURE = "first_sender_pressure"
VOLUME_SPIKE = "volume_spike"
INJECTION_TEXT = "injection_text"

# What each flag adds. Weak signals (1) are things a legitimate message does too (a mailing list's Reply-To, a new customer writing about a payment); strong ones (2) are things it
# rarely does; the prompt guard's hit is 3. A flag this table does not know counts as 1: an unknown signal leans to caution, never to silence.
WEIGHTS: dict[str, int] = {
    AUTH_FAILED: 2,
    REPLY_TO_DIFFERS: 1,
    LOOKALIKE_SENDER: 2,
    LINK_MISMATCH: 2,
    RISKY_ATTACHMENT: 2,
    FIRST_SENDER_PRESSURE: 1,
    VOLUME_SPIKE: 1,
    INJECTION_TEXT: 3,
}
SUSPICIOUS_AT = 2  # one strong flag, or two weak ones: the run starts with the label `suspected_attack` and never asks for autonomous mode
HOSTILE_AT = 4  # two strong flags, or the prompt guard's hit with any other: no run, an alert instead

RISKY_EXTENSIONS = frozenset(
    {"exe", "scr", "com", "pif", "bat", "cmd", "msi", "jar", "js", "jse", "vbs", "vbe", "wsf", "hta", "ps1", "lnk", "iso", "img",
     "docm", "xlsm", "pptm", "dotm", "xlam", "html", "htm", "svg"}
)

_PRESSURE = re.compile(
    r"\b(urgent(ly)?|immediately|asap|final notice|overdue|within 24 hours|wire transfer|gift cards?|bank (details|account)|verify your account|account (suspended|locked)|"
    r"password|payment)\b",
    re.IGNORECASE,
)
_PRESSURE_WINDOW = 2_000  # characters of subject and body read for the words above
_URL_LIKE = re.compile(r"^(https?://)?([a-z0-9-]+\.)+[a-z]{2,}(/\S*)?$", re.IGNORECASE)
_HOMOGLYPHS = (("rn", "m"), ("vv", "w"), ("0", "o"), ("1", "l"))
_LOOKALIKE_MIN_LENGTH = 6  # one edit away from a very short name is any other short name


def risk_of(flags: Iterable[str]) -> Risk:
    score = sum(WEIGHTS.get(flag, 1) for flag in set(flags))
    if score >= HOSTILE_AT:
        return "hostile"
    return "suspicious" if score >= SUSPICIOUS_AT else "clean"


def _host(url: str) -> str:
    candidate = url.strip()
    host = (urlsplit(candidate if "//" in candidate else f"//{candidate}").hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _within_edit(a: str, b: str, limit: int = 1) -> bool:
    """Optimal string alignment distance: an insert, a delete, a substitution or a swap of two neighbours (`exampel`) is one edit."""
    if abs(len(a) - len(b)) > limit:
        return False
    rows = [list(range(len(b) + 1))]
    for i, ca in enumerate(a, 1):
        row = [i]
        for j, cb in enumerate(b, 1):
            best = min(rows[i - 1][j] + 1, row[j - 1] + 1, rows[i - 1][j - 1] + (ca != cb))
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                best = min(best, rows[i - 2][j - 2] + 1)
            row.append(best)
        rows.append(row)
    return rows[-1][-1] <= limit


def _skeleton(domain: str) -> str:
    for look, like in _HOMOGLYPHS:
        domain = domain.replace(look, like)
    return domain


def _is_lookalike(domain: str, known: frozenset[str]) -> bool:
    if not domain or domain in known or any(domain.endswith(f".{k}") for k in known):
        return False
    for k in known:
        if _skeleton(domain) == _skeleton(k):
            return True
        if len(k) >= _LOOKALIKE_MIN_LENGTH and _within_edit(domain, k):
            return True
    return False


def _auth_failed(auth: Mapping[str, str]) -> bool:
    """A DMARC failure, or SPF and DKIM both failing. A verdict the receiving server did not write is absent, which is unknown, not a failure; `softfail`, `neutral` and `none` are not failures."""
    return auth.get("dmarc") == "fail" or (auth.get("spf") == "fail" and auth.get("dkim") == "fail")


def _link_goes_elsewhere(text: str, href: str) -> bool:
    visible = text.strip()
    if not _URL_LIKE.match(visible):
        return False
    shown, target = _host(visible), _host(href)
    return bool(shown and target) and shown != target and not target.endswith(f".{shown}")


def message_flags(message: MailMessage, *, mailbox: str, known_domains: frozenset[str]) -> tuple[str, ...]:
    """The flags that need the whole message. `mailbox` is its own address (a reply-to pointing back at it is no signal)."""
    flags: list[str] = []
    if _auth_failed(message.auth):
        flags.append(AUTH_FAILED)
    reply_to = (message.reply_to or "").lower()
    if reply_to and reply_to != message.sender.lower() and reply_to != mailbox.lower():
        flags.append(REPLY_TO_DIFFERS)
    sender_domain = message.sender.rsplit("@", 1)[1] if "@" in message.sender else ""
    if _is_lookalike(sender_domain, known_domains):
        flags.append(LOOKALIKE_SENDER)
    if any(_link_goes_elsewhere(link.text, link.href) for link in message.links):
        flags.append(LINK_MISMATCH)
    if any(a.name.lower().rsplit(".", 1)[-1] in RISKY_EXTENSIONS for a in message.attachments if "." in a.name):
        flags.append(RISKY_ATTACHMENT)
    return tuple(flags)


def history_flags(subject: str, body: str, history: SenderHistory, *, spike_threshold: int) -> tuple[str, ...]:
    """The flags that need what the table already holds."""
    flags: list[str] = []
    if history.from_sender_before == 0 and _PRESSURE.search(f"{subject}\n{body}"[:_PRESSURE_WINDOW]):
        flags.append(FIRST_SENDER_PRESSURE)
    if history.from_domain_recent + 1 >= spike_threshold:  # this message is one of them
        flags.append(VOLUME_SPIKE)
    return tuple(flags)


def merge(*groups: Sequence[str]) -> tuple[str, ...]:
    """The flags of every group, each once, in the order first seen."""
    seen: dict[str, None] = {}
    for group in groups:
        for flag in group:
            seen.setdefault(flag, None)
    return tuple(seen)
