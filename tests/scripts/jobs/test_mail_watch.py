"""The mail watcher's process (scripts/jobs/mail_watch.py, specs/033): how it reaches the API as the service account, and what it does when it cannot.

The pass itself is `tests/mailbox/test_watch.py`'s. Here: the HTTP starter against a recorded server (one sign-in per run, never retried after a refusal, every status mapped to the word the
pass understands), and the exits a cron job's owner sees."""
import json

import httpx
import pytest

from app.adapters.inbound.channels import oauth
from app.core import metrics
from app.mailbox.watch import Report, SignInRefusedError
from scripts.jobs import mail_watch
from scripts.jobs.mail_watch import ApiRunStarter
from tests.conftest import metric_value

CALL = {"domain": "support", "playbook": "mail-customer-complaint", "ref": "m1", "labels": ("needs_reply", "unknown_sender"), "autonomous": False}


@pytest.fixture
def configured(monkeypatch):
    for name, value in {
        "mail_watch_tenant": "acme", "mail_watch_username": "svc-mail", "mail_watch_password": "pw-not-printed", "mail_watch_mailbox": "team@corp.com",
        "channel_api_url": "https://api.example.test", "web_auth_issuer": "https://auth.example.test", "web_auth_audience": "https://api.example.test",
    }.items():
        monkeypatch.setattr(mail_watch.settings, name, value)


@pytest.fixture
def sign_in(monkeypatch):
    calls: list[dict] = []

    async def fake(http, issuer, **kwargs):
        calls.append({"issuer": issuer, **kwargs})
        if fake.refuse:
            raise oauth.SignInRefusedError("credentials")
        return oauth.Tokens(access_token="tok-1", refresh_token=None, expires_at=9e12)

    fake.refuse = False  # type: ignore[attr-defined] - a switch on the fake, read above
    monkeypatch.setattr(oauth, "password_sign_in", fake)
    fake.calls = calls  # type: ignore[attr-defined]
    return fake


def server(status: int = 202, body: object = None, *, seen: list | None = None, error: Exception | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if error is not None:
            raise error
        return httpx.Response(status, json=body if body is not None else {"thread_id": "sysrun:x", "request_id": "r", "started": True})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_a_start_goes_to_the_door_as_the_service_account_with_the_closed_form_and_the_domain_header(configured, sign_in):
    seen: list[httpx.Request] = []
    async with server(seen=seen) as http:
        result = await ApiRunStarter(http).start(**CALL)
    assert result == "started"
    request = seen[0]
    assert (request.method, str(request.url), request.headers["authorization"], request.headers["x-domain"]) == (
        "POST", "https://api.example.test/v1/system-runs", "Bearer tok-1", "support"
    )
    assert json.loads(request.content) == {"playbook": "mail-customer-complaint", "ref": "m1", "labels": ["needs_reply", "unknown_sender"], "autonomous": False}
    assert set(json.loads(request.content)) == {"playbook", "ref", "labels", "autonomous"}  # nothing the sender wrote is a field of the request


async def test_the_sign_in_names_the_tenants_client_and_the_service_account_and_happens_once_per_run(configured, sign_in):
    async with server() as http:
        starter = ApiRunStarter(http)
        await starter.start(**CALL)
        await starter.start(**CALL | {"ref": "m2"})
    assert len(sign_in.calls) == 1
    call = sign_in.calls[0]
    assert (call["client_id"], call["organization"], call["username"], call["issuer"], call["resource"]) == (
        "api-acme", "acme", "svc-mail", "https://auth.example.test", "https://api.example.test"
    )


async def test_a_refused_sign_in_is_not_tried_again_in_the_same_run(configured, sign_in):
    sign_in.refuse = True
    async with server() as http:
        starter = ApiRunStarter(http)
        for _ in range(3):
            with pytest.raises(SignInRefusedError):
                await starter.start(**CALL)
    assert len(sign_in.calls) == 1  # a wrong password repeated is how an account gets locked


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (202, {"thread_id": "t", "request_id": "r", "started": True}, "started"),
        (202, {"thread_id": "t", "request_id": "r", "started": False}, "already_started"),
        (202, "not an object", "started"),
        (429, None, "limit"),
        (403, None, "forbidden"),
        (401, None, "forbidden"),
        (422, None, "rejected"),
        (500, None, "failed"),
        (503, None, "failed"),
        (404, None, "failed"),
    ],
)
async def test_every_status_the_api_can_answer_is_mapped_to_a_word_the_pass_understands(configured, sign_in, status, body, expected):
    async with server(status, body) as http:
        assert await ApiRunStarter(http).start(**CALL) == expected


async def test_an_api_that_cannot_be_reached_is_a_failed_start_not_an_exception(configured, sign_in):
    async with server(error=httpx.ConnectError("down")) as http:
        assert await ApiRunStarter(http).start(**CALL) == "failed"


def test_the_settings_an_unconfigured_watcher_lacks_are_named_and_never_valued(monkeypatch):
    for name in ("mail_watch_tenant", "mail_watch_mailbox", "mail_watch_username", "mail_watch_password"):
        monkeypatch.setattr(mail_watch.settings, name, "")
    monkeypatch.setattr(mail_watch.settings, "mail_watch_password", "   ")
    assert mail_watch.missing_settings() == ["MAIL_WATCH_TENANT", "MAIL_WATCH_MAILBOX", "MAIL_WATCH_USERNAME", "MAIL_WATCH_PASSWORD"]


async def test_an_unconfigured_run_does_nothing_prints_what_is_missing_and_exits_two(monkeypatch, capsys):
    monkeypatch.setattr(mail_watch.settings, "mail_watch_tenant", "")
    before = metric_value(metrics.agent_mail_watch_runs_total, outcome="not_configured")
    assert await mail_watch.run_once(dry_run=False) == 2
    assert "MAIL_WATCH_TENANT" in capsys.readouterr().out
    assert metric_value(metrics.agent_mail_watch_runs_total, outcome="not_configured") == before + 1


@pytest.mark.parametrize(
    ("outcome", "code"), [("ok", 0), ("source_failed", 1), ("signin_refused", 1), ("start_refused", 1), ("not_configured", 2)]
)
def test_the_exit_code_tells_cron_what_happened(outcome, code):
    assert mail_watch.exit_code(Report(outcome=outcome)) == code


def test_what_the_operator_reads_carries_counts_and_never_a_credential_or_a_message(configured):
    report = Report(outcome="signin_refused", stored=3, waiting=3)
    text = mail_watch.describe(report)
    assert "service account could not sign in" in text and "3 new" in text
    assert "pw-not-printed" not in text


def test_the_json_report_is_counts_and_closed_words_under_the_names_a_scenario_expects():
    """`--json` is what the mail demo compares with a scenario's `pass` expectations (scenarios/mail/README.md): the same names, nothing a sender wrote."""
    from collections import Counter

    from app.mailbox.watch import Alert
    from scripts.mail_scenarios.catalog import PASS_COUNTS

    report = Report(stored=4, routed=Counter({"support": 2}), alerts=[Alert("m1", "evil.example", ("lookalike_domain",))], unplaced=1, replied=1)

    found = mail_watch.counts(report)

    assert set(PASS_COUNTS) <= set(found)
    assert (found["started"], found["held_back"], found["fell_through"], found["replied"]) == (2, 1, 1, 1)
    assert "evil.example" not in json.dumps(found)


def test_an_unconfigured_mailpit_source_names_its_own_setting_not_gmails(monkeypatch):
    monkeypatch.setattr(mail_watch.settings, "mail_source", "mailpit")

    assert "MAILPIT_URL" in mail_watch.describe(Report(outcome="not_configured"))
