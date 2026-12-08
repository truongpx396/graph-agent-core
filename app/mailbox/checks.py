"""The deterministic checks on a message (specs/033): facts about it that code can state without a model, each a named flag, and the risk they add up to.

Why code first: a classifier reads attacker-written text and a miss is silent, so what can be checked structurally is. None of this is a security boundary either (an attacker who
knows the list can avoid every flag); what it buys is that the cases the sender cannot easily avoid (an authentication failure, a link that goes somewhere else than it says, an
executable attached) take away autonomy and, together, stop the run. The boundary is the approval gate, which no flag opens.

Two kinds of flag, because of what each needs:
- `message_flags` need the whole message (its authentication results, its links, its attachments, its display name, its raw text), which the stored row does not keep, so they
  are computed when it is fetched and stored with the row. `clean_message` is what is stored: the same message without the invisible characters.
- `history_flags` need what the table already holds (a first-time sender, a spike from one domain, a new domain in a known thread) and are computed when the message is decided.
- `injection_text` is the ml-service prompt guard's verdict on the text (`app/core/moderation.py`); the pipeline asks it.
- `auto_generated` weighs nothing: it is not a risk but a reason to start nothing (the pipeline skips such a message unless the rest holds it back).

Pure: no I/O, no clock. The weights are named constants, held by tests, so a change to one is a visible decision.
"""
import contextlib
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from urllib.parse import urlsplit

from app.ports.outbound.mail import Attachment, MailMessage, Risk, SenderHistory

AUTH_FAILED = "auth_failed"
REPLY_TO_DIFFERS = "reply_to_differs"
LOOKALIKE_SENDER = "lookalike_sender"
LINK_MISMATCH = "link_mismatch"
RISKY_ATTACHMENT = "risky_attachment"
FIRST_SENDER_PRESSURE = "first_sender_pressure"
VOLUME_SPIKE = "volume_spike"
INJECTION_TEXT = "injection_text"
HIDDEN_TEXT = "hidden_text"
OBFUSCATED_TEXT = "obfuscated_text"
THREAD_NEW_SENDER = "thread_new_sender"
DISPLAY_NAME_MISMATCH = "display_name_mismatch"
AUTO_GENERATED = "auto_generated"

# What each flag adds. Weak signals (1) are things a legitimate message does too (a mailing list's Reply-To, a new customer writing about a payment, a newsletter's hidden
# preheader, a customer's colleague joining a thread); strong ones (2) are things it rarely does; the prompt guard's hit is 3. A flag this table does not know counts as 1: an
# unknown signal leans to caution, never to silence.
WEIGHTS: dict[str, int] = {
    AUTH_FAILED: 2,
    REPLY_TO_DIFFERS: 1,
    LOOKALIKE_SENDER: 2,
    LINK_MISMATCH: 2,
    RISKY_ATTACHMENT: 2,
    FIRST_SENDER_PRESSURE: 1,
    VOLUME_SPIKE: 1,
    INJECTION_TEXT: 3,
    HIDDEN_TEXT: 1,
    OBFUSCATED_TEXT: 2,
    THREAD_NEW_SENDER: 1,
    DISPLAY_NAME_MISMATCH: 1,
    AUTO_GENERATED: 0,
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
# Letters of other scripts that a reader takes for a Latin one in a domain name (after NFKC, which already folds full-width and styled letters). Not Unicode's whole
# confusables table: the common ones an attacker registers, so a test can hold each.
_CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "ё": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i", "ї": "i", "ј": "j", "ѕ": "s", "ԁ": "d", "һ": "h", "ӏ": "l", "к": "k",
    "ԛ": "q", "ԝ": "w", "ɡ": "g", "ɑ": "a", "ı": "i",
    "α": "a", "ο": "o", "ρ": "p", "ν": "v", "ι": "i", "κ": "k", "τ": "t", "υ": "u", "χ": "x", "γ": "y", "ϲ": "c",
})
# Characters that draw nothing. Always removed: a zero-width space, a word joiner, a byte-order mark, a soft hyphen, and the direction overrides and isolates (which reorder
# what a reader sees: `exe.pdf` reads as `fdp.exe`). Removed only between two Latin letters or digits: the zero-width joiner and non-joiner, which Persian, Indic scripts and
# emoji need.
_ALWAYS_INVISIBLE = "\u200b\u2060\ufeff\u00ad\u180e\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
_ALWAYS_INVISIBLE_RE = re.compile(f"[{_ALWAYS_INVISIBLE}]")
_JOINER_IN_WORD = re.compile("(?<=[A-Za-z0-9])[\u200c\u200d]+(?=[A-Za-z0-9])")
_OVERRIDE = re.compile("[\u202d\u202e\u2066-\u2069]")
_HIDDEN_IN_WORD = re.compile("(?<=\\w)[\u200b\u2060\ufeff\u180e]+(?=\\w)")  # the soft hyphen is a hyphenation hint, so it is removed but not a flag; a joiner counts only between Latin letters (`_JOINER_IN_WORD`)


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


def _comparable(text: str) -> str:
    """What a reader sees in a domain (or a name): punycode labels decoded, NFKC (full-width and styled letters folded), lower-case, and the common Cyrillic and Greek
    lookalikes mapped to the Latin letter they pass for. `xn--rbitly-…` and `оrbitly` (a Cyrillic `о`) both become `orbitly`."""
    if text.isascii() and "xn--" in text:
        with contextlib.suppress(UnicodeError):  # not valid punycode: compared as it is written
            text = text.encode("ascii").decode("idna")
    return unicodedata.normalize("NFKC", text).casefold().translate(_CONFUSABLES)


def _is_lookalike(domain: str, known: frozenset[str]) -> bool:
    if not domain or domain in known or any(domain.endswith(f".{k}") for k in known):
        return False
    seen = _comparable(domain)
    for k in known:
        if seen == k or _skeleton(seen) == _skeleton(k):
            return True
        if len(k) >= _LOOKALIKE_MIN_LENGTH and _within_edit(seen, k):
            return True
    return False


def clean_text(text: str) -> str:
    """The text without the characters that draw nothing (`_ALWAYS_INVISIBLE`, and a joiner between two Latin letters or digits). What is stored, screened and shown to the
    agent: a zero-width space inside `pass<ZWSP>word` hides the word from every pattern and from the guard."""
    return _JOINER_IN_WORD.sub("", _ALWAYS_INVISIBLE_RE.sub("", text))


def clean_message(message: MailMessage) -> MailMessage:
    """The message as it is stored: subject, text, display name and attachment names cleaned. The flags are computed on the message as it came (`message_flags`)."""
    return replace(
        message,
        subject=clean_text(message.subject),
        text=clean_text(message.text),
        sender_name=clean_text(message.sender_name),
        attachments=tuple(Attachment(clean_text(a.name), a.content_type, a.size) for a in message.attachments),
    )


def _obfuscated(text: str) -> bool:
    """An invisible character inside a word, or a direction override anywhere: nothing a person types, and how a word is hidden from a filter."""
    return bool(_HIDDEN_IN_WORD.search(text) or _JOINER_IN_WORD.search(text) or _OVERRIDE.search(text))


def _risky_attachment(name: str) -> bool:
    """An extension that runs or carries macros, read the way the system that opens it does (invisible characters gone, trailing dots and spaces dropped, as Windows does), or a
    direction override in the name, which exists to show another extension than the real one."""
    if _OVERRIDE.search(name):
        return True
    shown = clean_text(name).strip().rstrip(". ").lower()
    return "." in shown and shown.rsplit(".", 1)[-1] in RISKY_EXTENSIONS


def _names(name: str, domain: str) -> bool:
    """Whether a display name names a domain: the domain itself, or its first label as words (`orbitly`, `northwind-retail` as "Northwind Retail") when that label is long
    enough to be a name and not a common word. Matched as whole words, so "Examples" does not name `example.com`."""
    seen = _comparable(name)
    if domain in seen:
        return True
    label = domain.split(".", 1)[0]
    if len(label.replace("-", "")) < 4:
        return False
    words = " ".join(re.findall(r"[a-z0-9]+", seen))
    return f" {' '.join(label.split('-'))} " in f" {words} "


def _display_name_mismatch(name: str, sender_domain: str, known: frozenset[str]) -> bool:
    """The display name names a known domain and the address is not from it: "Orbitly Billing" <billing@freemail.example>. Passes SPF, DKIM and DMARC, which is why it is
    the most common phishing there is. A known sender naming another known company (a partner) is a weak signal too, which is what weight 1 says."""
    if not name:
        return False
    return any(not (sender_domain == k or sender_domain.endswith(f".{k}")) and _names(name, k) for k in known)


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
    """The flags that need the whole message, as it came (before `clean_message`). `mailbox` is its own address (a reply-to pointing back at it is no signal)."""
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
    if any(_risky_attachment(a.name) for a in message.attachments):
        flags.append(RISKY_ATTACHMENT)
    if message.hidden_text:
        flags.append(HIDDEN_TEXT)
    if any(_obfuscated(text) for text in (message.subject, message.text, message.sender_name)):
        flags.append(OBFUSCATED_TEXT)
    if _display_name_mismatch(message.sender_name, sender_domain, known_domains):
        flags.append(DISPLAY_NAME_MISMATCH)
    if message.automatic:
        flags.append(AUTO_GENERATED)
    return tuple(flags)


def history_flags(subject: str, body: str, history: SenderHistory, *, spike_threshold: int, own_domain: bool = False) -> tuple[str, ...]:
    """The flags that need what the table already holds. `own_domain`: the sender is from the mailbox's own domain, so a colleague joining a customer's thread is no signal."""
    flags: list[str] = []
    if history.from_sender_before == 0 and _PRESSURE.search(f"{subject}\n{body}"[:_PRESSURE_WINDOW]):
        flags.append(FIRST_SENDER_PRESSURE)
    if history.from_domain_recent + 1 >= spike_threshold:  # this message is one of them
        flags.append(VOLUME_SPIKE)
    if history.thread_before and not history.thread_from_domain and not own_domain:  # someone else's conversation, and nobody from this domain was in it
        flags.append(THREAD_NEW_SENDER)
    return tuple(flags)


def merge(*groups: Sequence[str]) -> tuple[str, ...]:
    """The flags of every group, each once, in the order first seen."""
    seen: dict[str, None] = {}
    for group in groups:
        for flag in group:
            seen.setdefault(flag, None)
    return tuple(seen)
