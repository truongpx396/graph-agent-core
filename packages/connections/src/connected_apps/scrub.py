"""Credential shapes, removed from anything the package logs, raises or returns (specs/038 FR-020).

A provider's error can echo the token it refused, a redirect can carry a code, and a person pastes a bot token into the wrong field. None of
that may reach a log line, an exception's text, a tool result or a page. `scrub` replaces each shape with `[redacted]`; `get_logger`
gives a module a logger that does it to every record, whoever formats them.
"""
import logging
import re

REDACTED = "[redacted]"

_SHAPES = re.compile(
    "|".join(
        (
            r"ya29\.[\w.-]+",  # a Google access token
            r"1//[\w-]{20,}",  # a Google refresh token
            r"xox[a-z](?:\.xox[a-z])?-[\w-]+",  # a Slack token (user, bot, refresh `xoxe-`, and one that expires, `xoxe.xoxp-`)
            r"(?:\b|(?<=/bot))\d{6,12}:[\w-]{30,}",  # a Telegram bot token, on its own or in a Bot API URL
            r"(?:secret|\bntn|\bnrt)_[A-Za-z0-9]{20,}",  # a Notion token: the older form, and an access and a refresh token
            r"EAA[A-Za-z0-9]{30,}",  # a Facebook token
            r"\bbearer\s+[\w.~+/=-]+",
            r"\b(?:access_token|refresh_token|id_token|client_secret|code_verifier|code)=[^&\s\"']+",
            r"\"(?:access_token|refresh_token|id_token|client_secret)\"\s*:\s*\"[^\"]*\"",
        )
    ),
    re.IGNORECASE,  # once for the whole pattern: an inline (?i) is allowed only at its start
)


def scrub(text: str) -> str:
    return _SHAPES.sub(REDACTED, text)


class _ScrubFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = scrub(record.getMessage())
        record.args = None
        if record.exc_text:
            record.exc_text = scrub(record.exc_text)
        return True


_FILTER = _ScrubFilter()


def get_logger(name: str) -> logging.Logger:
    """A module's logger with the scrub filter on it. On the logger itself: a logger's filters run only for records made there, never for a
    child's, so one filter on `connected_apps` would miss `connected_apps.flows`."""
    logger = logging.getLogger(name)
    if _FILTER not in logger.filters:
        logger.addFilter(_FILTER)
    return logger
