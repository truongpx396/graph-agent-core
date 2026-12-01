"""What a conversation has used, beside what it takes of the window (`GET /chat/sessions/{thread_id}/context`, COST_GOVERNANCE.md pattern 51)."""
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


def _row(thread_id: str, *, tenant: str | None = None, principal: str | None = None, tokens: int = 100, cost: float | None = 0.001):
    return {
        "event_id": f"{thread_id}:{tenant}:{principal}:{tokens}", "thread_id": thread_id, "total_tokens": tokens, "cost_usd": cost,
        "tenant": tenant or TEST_CTX["tenant"], "principal": principal or TEST_CTX["principal"],
    }


async def _used(rows):
    store = InMemoryUsageEventStore()
    store.rows.extend(rows)
    with ports.usage_events.overriding(store):
        return (await module.get_context_usage("t1", TEST_CTX))["conversation_usage"]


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
