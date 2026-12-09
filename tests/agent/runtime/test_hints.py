"""A worker tells the pages that may read a conversation that a turn started or ended in it (specs/035; `app/agent/runtime/hints.py`).

The audience is the rule of `app/core/hint_audience.py`, read from the conversation's row, not from the job's own ctx (a teammate's turn in someone else's conversation is
sent with the teammate's ctx). Nothing here may ever fail the job that sent a hint.
"""
import asyncio

import pytest

from app.agent.runtime import hints, sessions
from app.agent.runtime.core import bind_domain
from app.core import hint_audience, metrics
from app.core.session_access import AccessRules
from app.ports.outbound.hints import Hint
from app.ports.outbound.sessions import session_store
from tests.conftest import metric_value as count
from tests.fakes.sessions import InMemorySessionStore

CTX = {"tenant": "acme", "principal": "alice", "claims": {}}
TEAM = AccessRules(flagged_domains=frozenset({"ops"}), reader_roles=frozenset({"reader"}))


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(hints, "HINTS_ENABLED", True)
    monkeypatch.setattr(sessions, "access_rules", lambda: TEAM)


@pytest.fixture
def rows():
    store = InMemorySessionStore()
    with session_store.overriding(store):
        yield store


def _sent(outcome, kind="started"):
    return count(metrics.agent_hint_published_total, kind=kind, outcome=outcome)


async def test_a_persons_own_conversation_is_told_to_that_person_only(rows, hint_bus):
    rows.add("t-1", tenant="acme", principal="alice", domain="ecorp")

    await hints.announce(CTX, "t-1", "started")

    assert hint_bus.published == [((hint_audience.person_channel("acme", "alice"),), Hint("started", "t-1", "ecorp"))]


async def test_a_team_run_is_told_to_its_owner_and_to_the_domains_readers(rows, hint_bus):
    rows.add("sysrun:1", tenant="acme", principal="service", domain="ops", shared=True)

    with bind_domain("ops"):
        await hints.announce({"tenant": "acme", "principal": "service", "claims": {}}, "sysrun:1", "settled")

    assert hint_bus.published == [
        ((hint_audience.person_channel("acme", "service"), hint_audience.domain_channel("acme", "ops")), Hint("settled", "sysrun:1", "ops"))
    ]


async def test_the_audience_is_the_conversations_owner_not_the_person_whose_job_it_is(rows, hint_bus):
    rows.add("t-2", tenant="acme", principal="alice", domain="ops", shared=True)  # a teammate answers or continues alice's team conversation

    with bind_domain("ops"):
        await hints.announce({"tenant": "acme", "principal": "bob", "claims": {}}, "t-2", "started")

    channels = hint_bus.published[0][0]
    assert hint_audience.person_channel("acme", "alice") in channels
    assert hint_audience.person_channel("acme", "bob") not in channels


async def test_a_persons_own_conversation_in_a_team_domain_is_not_told_to_the_team(rows, hint_bus):
    rows.add("t-3", tenant="acme", principal="alice", domain="ops", shared=False)

    with bind_domain("ops"):
        await hints.announce(CTX, "t-3", "started")

    assert hint_bus.published[0][0] == (hint_audience.person_channel("acme", "alice"),)


async def test_a_conversation_with_no_row_is_told_to_nobody_and_counted(rows, hint_bus):
    before = _sent("no_session")

    await hints.announce(CTX, "unknown", "started")

    assert hint_bus.published == [] and _sent("no_session") == before + 1


async def test_another_tenants_conversation_is_not_found_so_it_is_told_to_nobody(rows, hint_bus):
    rows.add("t-4", tenant="other", principal="alice", domain="ecorp")  # same thread id, a different tenant's row

    await hints.announce(CTX, "t-4", "started")

    assert hint_bus.published == []


async def test_a_hint_is_counted_as_sent(rows, hint_bus):
    rows.add("t-5")
    before = _sent("sent", "settled")

    await hints.announce(CTX, "t-5", "settled")

    assert _sent("sent", "settled") == before + 1


async def test_nothing_is_looked_up_or_published_while_hints_are_off(monkeypatch, hint_bus):
    class Spy:
        async def find(self, *args):
            raise AssertionError("looked up")

    monkeypatch.setattr(hints, "HINTS_ENABLED", False)
    with session_store.overriding(Spy()):  # type: ignore[arg-type]  # a spy that must never be called
        await hints.announce(CTX, "t-6", "started")

    assert hint_bus.published == []


@pytest.mark.parametrize("ctx", [None, {"tenant": "", "principal": "alice"}, {"tenant": "acme", "principal": ""}])
async def test_a_job_without_a_usable_ctx_says_nothing(rows, hint_bus, ctx):
    rows.add("t-7")

    await hints.announce(ctx, "t-7", "started")
    await hints.announce(CTX, "", "started")

    assert hint_bus.published == []


async def test_a_bus_that_fails_is_counted_and_never_raises(rows, hint_bus):
    rows.add("t-8")
    hint_bus.fail = ConnectionError("redis is down")
    before = _sent("failed")

    await hints.announce(CTX, "t-8", "started")

    assert _sent("failed") == before + 1


async def test_a_session_store_that_fails_is_counted_and_never_raises(hint_bus):
    class Broken:
        async def find(self, *args):
            raise RuntimeError("postgres is down")

    before = _sent("failed")
    with session_store.overriding(Broken()):  # type: ignore[arg-type]  # a store that fails
        await hints.announce(CTX, "t-9", "started")

    assert _sent("failed") == before + 1 and hint_bus.published == []


async def test_a_bus_that_hangs_holds_the_worker_for_no_longer_than_the_bound(monkeypatch, rows, hint_bus):
    rows.add("t-10")

    async def hang(channels, hint):
        await asyncio.sleep(30)

    monkeypatch.setattr(hint_bus, "publish", hang)
    monkeypatch.setattr(hints, "PUBLISH_TIMEOUT_SECONDS", 0.05)
    before = _sent("failed")

    await asyncio.wait_for(hints.announce(CTX, "t-10", "started"), timeout=2)

    assert _sent("failed") == before + 1
