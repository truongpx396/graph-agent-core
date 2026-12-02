"""What a conversation has used, beside what it takes of the window (`GET /chat/sessions/{thread_id}/context`, COST_GOVERNANCE.md pattern 51)."""
from datetime import UTC, datetime, timedelta

import pytest

from app.agent.runtime import context_usage as module
from app.agent.runtime import core as runtime_module
from app.core import metrics
from app.ports.outbound import cost as ports
from tests.conftest import TEST_CTX, metric_value
from tests.fakes.cost import InMemoryUsageEventStore


@pytest.fixture(autouse=True)
def empty_thread(monkeypatch):
    class _Graph:
        async def aget_state(self, config):
            return type("S", (), {"values": {}})()

    async def graph():
        return _Graph()

    monkeypatch.setattr(runtime_module, "init_graph_async", graph)


NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


def _row(
    thread_id: str, *, tenant: str | None = None, principal: str | None = None, tokens: int = 100, cost: float | None = 0.001,
    kind: str = "chat", cached: int = 0, minutes_ago: int = 0,
):
    return {
        "event_id": f"{thread_id}:{tenant}:{principal}:{tokens}:{kind}:{minutes_ago}", "thread_id": thread_id, "total_tokens": tokens, "cost_usd": cost,
        "tenant": tenant or TEST_CTX["tenant"], "principal": principal or TEST_CTX["principal"],
        "kind": kind, "input_tokens": tokens, "cached_input_tokens": cached, "occurred_at": NOW - timedelta(minutes=minutes_ago),
    }


async def _used(rows):
    store = InMemoryUsageEventStore()
    store.rows.extend(rows)
    with ports.usage_events.overriding(store):
        return (await module.get_context_usage("t1", TEST_CTX))["conversation_usage"]


async def _last(rows):
    store = InMemoryUsageEventStore()
    store.rows.extend(rows)
    with ports.usage_events.overriding(store):
        return (await module.get_context_usage("t1", TEST_CTX))["last_model_call"]


async def test_the_last_call_is_the_newest_answer_of_this_conversation_and_says_how_much_of_it_the_provider_cached():
    last = await _last([_row("t1", tokens=1000, cached=0, minutes_ago=9), _row("t1", tokens=2000, cached=1300, minutes_ago=2)])

    assert last == {"input_tokens": 2000, "cached_input_tokens": 1300, "at": NOW - timedelta(minutes=2)}


async def test_a_follow_up_a_delegated_run_or_someone_elses_call_is_not_the_last_call():
    """The next answer is built on the last ANSWER's prompt: a follow-up call carries no tools, and a subagent has its own prompt."""
    last = await _last(
        [
            _row("t1", tokens=1000, cached=800, minutes_ago=5),
            _row("t1", tokens=50, kind="followups", minutes_ago=1), _row("t1:subagent:researcher:ab12", tokens=70, minutes_ago=1),
            _row("t1", tenant="other", tokens=30, minutes_ago=0), _row("t1", principal="someone-else", tokens=30, minutes_ago=0),
            _row("t10", tokens=40, minutes_ago=0),
        ]
    )

    assert (last["input_tokens"], last["cached_input_tokens"]) == (1000, 800)


async def test_a_conversation_with_no_call_has_no_last_call():
    assert await _last([]) is None


async def test_a_failed_read_of_the_last_call_leaves_the_breakdown_and_is_counted():
    class _Down(InMemoryUsageEventStore):
        async def last_call(self, tenant, principal, thread_id):
            raise ConnectionError("down")

    before = metric_value(metrics.agent_cost_governance_degraded_total, path="last_model_call_read")
    with ports.usage_events.overriding(_Down()):
        usage = await module.get_context_usage("t1", TEST_CTX)

    assert usage["last_model_call"] is None and usage["window_tokens"] > 0
    assert metric_value(metrics.agent_cost_governance_degraded_total, path="last_model_call_read") == before + 1


async def test_it_adds_every_call_of_the_conversation_delegated_runs_included_and_nobody_elses():
    used = await _used(
        [
            _row("t1", tokens=100), _row("t1:subagent:researcher:ab12", tokens=40),
            _row("t10", tokens=7), _row("t1", tenant="other", tokens=7), _row("t1", principal="someone-else", tokens=7),
        ]
    )

    assert used == {"tokens": 140, "cost_usd": pytest.approx(0.002), "model_calls": 2}


async def test_one_unpriced_call_makes_the_cost_unknown_not_smaller():
    assert (await _used([_row("t1"), _row("t1", tokens=5, cost=None)]))["cost_usd"] is None


async def test_a_failed_read_leaves_the_breakdown_and_is_counted():
    class _Down(InMemoryUsageEventStore):
        async def for_conversation(self, tenant, principal, thread_id):
            raise ConnectionError("down")

    before = metric_value(metrics.agent_cost_governance_degraded_total, path="conversation_usage_read")
    with ports.usage_events.overriding(_Down()):
        usage = await module.get_context_usage("t1", TEST_CTX)

    assert usage["conversation_usage"] is None and usage["window_tokens"] > 0
    assert metric_value(metrics.agent_cost_governance_degraded_total, path="conversation_usage_read") == before + 1
