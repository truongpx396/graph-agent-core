"""Who of a tenant reads its notices (specs/034, Part 4; `app/agent/runtime/notices.py`). The rule is the shared conversations' (`app/core/session_access.py`): a person with
a role in a domain the operator shared reads that domain's notices and the tenant's own; nobody else reads any, and another tenant's never."""
import pytest

from app.agent.runtime import notices
from app.core.config import settings
from tests.fakes.notices import InMemoryNoticeStore


def person(principal: str, *roles: str, tenant: str = "acme") -> dict:
    return {"tenant": tenant, "principal": principal, "claims": {"roles": list(roles)} if roles else {}}


@pytest.fixture
def kept(monkeypatch, notice_sink: InMemoryNoticeStore):
    monkeypatch.setattr(settings, "shared_session_domains", "")
    monkeypatch.setattr(settings, "system_run_domains", "support,ops")
    monkeypatch.setattr(settings, "shared_session_reader_roles", "team-reader")
    monkeypatch.setattr(settings, "shared_session_approver_roles", "team-lead,ops=oncall")
    return notice_sink


async def _texts(ctx) -> list[str]:
    return [n["text"] for n in await notices.list_notices(ctx)]


async def test_a_person_reads_the_notices_of_the_domains_they_hold_a_role_in_and_the_tenants_own_critical_first(kept):
    await kept.record("acme", "support", "support-runs", "info", "support run waiting", "sysrun:a")
    await kept.record("acme", "ops", "ops-runs", "info", "ops run waiting", "sysrun:b")
    await kept.record("acme", None, "mailbox-alerts", "critical", "suspected attack", None)

    assert await _texts(person("lead", "team-lead")) == ["suspected attack", "ops run waiting", "support run waiting"]
    assert await _texts(person("oncall", "oncall")) == ["suspected attack", "ops run waiting"], "an approver of one team reads nothing of another team's"
    assert await _texts(person("rita", "team-reader")) == ["suspected attack", "ops run waiting", "support run waiting"]


@pytest.mark.parametrize("ctx", [person("alice"), person("sam", "some-other-role"), person("svc", "system-runner"), None, {"tenant": "", "principal": "x", "claims": {}}])
async def test_anyone_without_a_role_in_a_team_domain_reads_nothing(kept, ctx):
    await kept.record("acme", None, "mailbox-alerts", "critical", "suspected attack", None)

    assert await notices.list_notices(ctx) == []


async def test_another_tenants_notices_are_never_read(kept):
    await kept.record("other", None, "mailbox-alerts", "critical", "theirs", None)

    assert await notices.list_notices(person("lead", "team-lead")) == []


async def test_nothing_is_read_until_the_operator_names_a_domain(kept, monkeypatch):
    monkeypatch.setattr(settings, "system_run_domains", "")
    await kept.record("acme", None, "mailbox-alerts", "critical", "suspected attack", None)

    assert await notices.list_notices(person("lead", "team-lead")) == []


async def test_a_notice_says_what_the_web_client_needs(kept):
    await kept.record("acme", "support", "support-runs", "critical", "run waiting", "sysrun:a")

    [notice] = await notices.list_notices(person("lead", "team-lead"))

    assert {k: notice[k] for k in ("domain", "channel", "severity", "text", "thread_id")} == {
        "domain": "support", "channel": "support-runs", "severity": "critical", "text": "run waiting", "thread_id": "sysrun:a",
    }
    assert isinstance(notice["id"], int) and notice["created_at"] is not None
