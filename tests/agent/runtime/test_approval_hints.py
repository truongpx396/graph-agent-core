"""app/agent/runtime/approval_hints.py: a worker's hint that a conversation waits (specs/030). It names ids only and it never raises."""
import pytest

from app.agent.runtime import approval_hints as runtime_hints
from app.agent.runtime.core import current_domain
from app.core import metrics
from app.ports.outbound.approval_hints import approval_hints
from tests.conftest import metric_value as _count


async def test_it_names_the_tenant_the_person_the_conversation_and_the_domain_that_ran_the_turn():
    sent = _count(metrics.agent_approval_hint_total, outcome="sent")

    await runtime_hints.announce({"tenant": "acme", "principal": "p-ann", "claims": {}}, "t-1")

    assert approval_hints.get().announced == [("acme", "p-ann", "t-1", current_domain())]
    assert _count(metrics.agent_approval_hint_total, outcome="sent") == sent + 1


@pytest.mark.parametrize("ctx", [None, {"tenant": "", "principal": "p"}, {"tenant": "acme", "principal": ""}], ids=["no ctx", "no tenant", "no person"])
async def test_a_ctx_that_names_nobody_announces_nothing(ctx):
    await runtime_hints.announce(ctx, "t-1")

    assert approval_hints.get().announced == []


async def test_a_conversation_with_no_id_announces_nothing():
    await runtime_hints.announce({"tenant": "acme", "principal": "p-ann", "claims": {}}, "")

    assert approval_hints.get().announced == []


async def test_a_failure_is_counted_and_logged_by_class_and_never_raised(caplog):
    approval_hints.get().fail = ConnectionError("redis down at 10.0.0.5")
    failed = _count(metrics.agent_approval_hint_total, outcome="failed")

    with caplog.at_level("WARNING"):
        await runtime_hints.announce({"tenant": "acme", "principal": "p-ann", "claims": {}}, "t-1")

    assert _count(metrics.agent_approval_hint_total, outcome="failed") == failed + 1
    assert [getattr(record, "error_class", None) for record in caplog.records] == ["ConnectionError"]
    assert "10.0.0.5" not in caplog.text
