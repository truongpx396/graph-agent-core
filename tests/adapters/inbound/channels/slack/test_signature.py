"""Who sent a request to the Slack bot (app/adapters/inbound/channels/slack/signature.py, specs/030). The expected value is computed here with the standard library from the
algorithm Slack documents (`v0=` + HMAC-SHA256 hex of `v0:<timestamp>:<raw body>`), not with the function under test."""
import hashlib
import hmac

import pytest

from app.adapters.inbound.channels.slack import signature

SECRET = "8f742231b10e8888abcd99yyyzzz85a5"
BODY = b"token=abc&team_id=T1&command=%2Fagent&text=approvals&response_url=https%3A%2F%2Fhooks.slack.com%2Fcommands%2FT1%2F1%2Fx"
NOW = 1_700_000_000.0
STAMP = str(int(NOW))


def slack_signature(secret=SECRET, stamp=STAMP, body=BODY):
    return "v0=" + hmac.new(secret.encode(), f"v0:{stamp}:".encode() + body, hashlib.sha256).hexdigest()


def test_a_request_signed_the_way_slack_documents_is_accepted():
    assert signature.verify(SECRET, STAMP, slack_signature(), BODY, now=NOW)


def test_the_signature_it_makes_is_the_one_slack_documents():
    assert signature.sign(SECRET, STAMP, BODY) == slack_signature()


@pytest.mark.parametrize(
    "case",
    [
        "another secret",
        "an altered body",
        "a replayed timestamp",
        "a stale request",
        "a request from the future",
        "no signature",
        "no timestamp",
        "a timestamp that is not a number",
        "a signature without the version",
    ],
)
def test_anything_else_is_refused(case):
    args = {"secret": SECRET, "timestamp": STAMP, "sig": slack_signature(), "body": BODY, "now": NOW}
    match case:
        case "another secret":
            args["sig"] = slack_signature(secret="someone-elses-secret-0000")
        case "an altered body":
            args["body"] = BODY + b"&x=1"
        case "a replayed timestamp":
            args["timestamp"] = str(int(NOW) - 1)  # signed for another moment: the string signed is different
        case "a stale request":
            args["timestamp"] = str(int(NOW) - signature.MAX_AGE_SECONDS - 1)
            args["sig"] = slack_signature(stamp=args["timestamp"])
        case "a request from the future":
            args["timestamp"] = str(int(NOW) + signature.MAX_AGE_SECONDS + 1)
            args["sig"] = slack_signature(stamp=args["timestamp"])
        case "no signature":
            args["sig"] = None
        case "no timestamp":
            args["timestamp"] = None
        case "a timestamp that is not a number":
            args["timestamp"] = "soon"
            args["sig"] = slack_signature(stamp="soon")
        case "a signature without the version":
            args["sig"] = slack_signature().removeprefix("v0=")

    assert not signature.verify(args["secret"], args["timestamp"], args["sig"], args["body"], now=args["now"])


def test_a_request_just_inside_the_window_is_accepted():
    stamp = str(int(NOW) - signature.MAX_AGE_SECONDS)

    assert signature.verify(SECRET, stamp, slack_signature(stamp=stamp), BODY, now=NOW)


def test_an_empty_secret_verifies_nothing_not_even_what_was_signed_with_it():
    """An HMAC keyed with nothing is a signature anybody can make: a bot started without a secret must not accept requests."""
    assert not signature.verify("", STAMP, slack_signature(secret=""), BODY, now=NOW)
