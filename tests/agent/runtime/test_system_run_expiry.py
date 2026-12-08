"""Cancelling the team runs nobody answered (specs/032, constitution 5.0.0 Principle II: cancelled, never approved).

`stream.cancel_run` is what `POST /chat/cancel` takes for a paused run (its own tests: `tests/agent/runtime/test_cancel_run.py`); here it is a fake that records what it was asked,
so this proves WHICH runs the sweep reaches and what it tells the team, not the graph."""
from datetime import UTC, datetime, timedelta

import pytest

from app.agent.runtime import system_run_expiry
from app.agent.runtime.core import current_domain
from app.core import metrics
from app.core.config import settings
from app.ports.outbound.notify import team_channel
from app.ports.outbound.sessions import session_store
from tests.conftest import metric_value
from tests.fakes.sessions import InMemorySessionStore
from tests.fakes.team_channel import RecordingTeamChannel

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
LONG_AGO = NOW - timedelta(hours=30)
RECENT = NOW - timedelta(hours=3)


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(settings, "system_run_pause_expiry_hours", 24)
    store, channel = InMemorySessionStore(), RecordingTeamChannel()
    asked: list[tuple[str, dict, str]] = []

    async def cancel(thread_id, ctx):
        asked.append((thread_id, ctx, current_domain()))  # the domain bound while it runs: the graph that cancels is that domain's
        return store.cancel_outcomes.get(thread_id, True)

    store.cancel_outcomes = {}  # type: ignore[attr-defined]  # a test says what cancelling each thread finds
    monkeypatch.setattr(system_run_expiry, "cancel_run", cancel)
    with session_store.overriding(store), team_channel.overriding(channel):
        yield store, channel, asked


def add(store, thread, *, shared=True, waiting=True, at=LONG_AGO, domain="support", principal="svc-mail", title="support-tier1-triage · 18c2"):
    store.add(thread, tenant="acme", principal=principal, domain=domain, shared=shared, last_active_at=at, title=title)
    store.rows[thread]["approval_waiting"] = waiting


async def test_a_team_run_unanswered_past_the_window_is_cancelled_as_its_owner_in_its_own_domain_and_the_team_is_told(world):
    store, channel, asked = world
    add(store, "run-1", domain="ops", title="ops-incident-response · INC-7")
    before = metric_value(metrics.agent_system_run_total, outcome="expired")

    result = await system_run_expiry.cancel_unanswered(now=NOW)

    assert (result.cancelled, result.cleared, result.failed) == (1, 0, 0)
    assert asked == [("run-1", {"tenant": "acme", "principal": "svc-mail", "claims": {}}, "ops")]
    (post,) = channel.posted
    assert (post["tenant"], post["domain"]) == ("acme", "ops") and "ops-incident-response · INC-7" in post["message"] and "Nothing was approved" in post["message"]
    assert post["thread_id"] == "run-1", "the notice links the conversation it is about"
    assert metric_value(metrics.agent_system_run_total, outcome="expired") == before + 1


async def test_a_run_inside_the_window_a_finished_one_and_a_persons_own_pause_are_left_alone(world):
    store, channel, asked = world
    add(store, "recent", at=RECENT)
    add(store, "answered", waiting=False)
    add(store, "never-recorded", waiting=None)
    add(store, "alices-own-pause", shared=False, principal="alice")  # the same age, but not the team's: no sweep of this kind touches a person's pause

    result = await system_run_expiry.cancel_unanswered(now=NOW)

    assert (result.cancelled, result.cleared, result.failed) == (0, 0, 0) and asked == [] and channel.posted == []


async def test_the_window_is_the_operators(world, monkeypatch):
    store, _, asked = world
    add(store, "run-1", at=NOW - timedelta(hours=5))

    assert (await system_run_expiry.cancel_unanswered(now=NOW)).cancelled == 0
    monkeypatch.setattr(settings, "system_run_pause_expiry_hours", 4)
    assert (await system_run_expiry.cancel_unanswered(now=NOW)).cancelled == 1 and [a[0] for a in asked] == ["run-1"]


async def test_a_mark_with_nothing_paused_behind_it_is_cleared_not_announced(world):
    """A run that ended or died without settling its mark: nothing to cancel, so the cap stops counting it and the team is not told of a cancellation that did not happen."""
    store, channel, _ = world
    add(store, "run-1")
    store.cancel_outcomes["run-1"] = False

    result = await system_run_expiry.cancel_unanswered(now=NOW)

    assert (result.cancelled, result.cleared) == (0, 1) and store.rows["run-1"]["approval_waiting"] is False and channel.posted == []


async def test_one_runs_failure_is_counted_and_does_not_stop_the_others(world, monkeypatch):
    store, channel, asked = world
    add(store, "bad", at=LONG_AGO - timedelta(hours=1))
    add(store, "good")
    calls = []

    async def cancel(thread_id, ctx):
        calls.append(thread_id)
        if thread_id == "bad":
            raise ConnectionError("checkpointer is down")
        return True

    monkeypatch.setattr(system_run_expiry, "cancel_run", cancel)

    result = await system_run_expiry.cancel_unanswered(now=NOW)

    assert calls == ["bad", "good"], "oldest first"
    assert (result.cancelled, result.failed) == (1, 1) and store.rows["bad"]["approval_waiting"] is True, "left as it was: the next sweep finds it again"
    assert len(channel.posted) == 1


async def test_a_dry_run_counts_and_changes_nothing(world):
    store, channel, asked = world
    add(store, "run-1")

    result = await system_run_expiry.cancel_unanswered(now=NOW, dry_run=True)

    assert (result.cancelled, result.dry_run) == (1, True) and asked == [] and channel.posted == [] and store.rows["run-1"]["approval_waiting"] is True


async def test_one_sweep_is_one_batch(world):
    store, _, asked = world
    for number in range(5):
        add(store, f"run-{number}", at=LONG_AGO - timedelta(minutes=number))

    result = await system_run_expiry.cancel_unanswered(now=NOW, limit=2)

    assert result.cancelled == 2 and [a[0] for a in asked] == ["run-4", "run-3"], "the oldest first"
