"""The Redis side of an approval hint (app/platform/approval_hints.py and app/adapters/outbound/redis/approval_hints.py, specs/030): a list per tenant, bounded, that keeps ids only."""
import json

from app.adapters.outbound.redis import approval_hints as adapter
from app.platform import approval_hints as hints
from app.ports.outbound import approval_hints as port
from tests.adapters.inbound.channels.slack.fakes import FakeRedis
from tests.fakes.conformance import mismatches


def test_the_adapter_matches_the_port():
    assert mismatches(port.approval_hints.port, adapter.RedisApprovalHints()) == []


async def test_what_a_worker_announces_is_what_a_bot_takes_first_in_first_out(monkeypatch):
    redis = FakeRedis()
    monkeypatch.setattr(adapter, "get_client", lambda: redis)

    await adapter.RedisApprovalHints().announce("acme", "p-ann", "t-1", "support")
    await adapter.RedisApprovalHints().announce("acme", "p-bo", "t-2", "sales")

    assert await hints.take_hint(redis, "acme", timeout_seconds=1) == {"principal": "p-ann", "thread_id": "t-1", "domain": "support"}
    assert await hints.take_hint(redis, "acme", timeout_seconds=1) == {"principal": "p-bo", "thread_id": "t-2", "domain": "sales"}
    assert await hints.take_hint(redis, "acme", timeout_seconds=1) is None


async def test_a_bot_of_one_tenant_never_takes_another_tenants_hint():
    redis = FakeRedis()
    await hints.push_hint(redis, "other", principal="p-x", thread_id="t-x", domain="support")

    assert await hints.take_hint(redis, "acme", timeout_seconds=1) is None
    assert await hints.take_hint(redis, "other", timeout_seconds=1) is not None


async def test_a_hint_carries_ids_and_nothing_a_person_wrote():
    redis = FakeRedis()
    await hints.push_hint(redis, "acme", principal="p-ann", thread_id="t-1", domain="support")

    (raw,) = redis.lists[hints.hints_key("acme")]

    assert set(json.loads(raw)) == {"principal", "thread_id", "domain"}


async def test_the_list_is_bounded_keeps_the_newest_and_expires():
    redis = FakeRedis()
    for number in range(hints.MAX_HINTS + 20):
        await hints.push_hint(redis, "acme", principal="p", thread_id=f"t-{number}", domain="support")

    key = hints.hints_key("acme")

    assert len(redis.lists[key]) == hints.MAX_HINTS
    assert json.loads(redis.lists[key][0])["thread_id"] == f"t-{hints.MAX_HINTS + 19}", "the newest is at the head"
    assert redis.ttls[key] == hints.HINT_TTL_SECONDS


async def test_a_list_entry_that_is_not_a_hint_is_skipped_not_raised():
    redis = FakeRedis()
    key = hints.hints_key("acme")
    for junk in ("not json", json.dumps([1]), json.dumps({"principal": "p"}), json.dumps({"principal": "p", "thread_id": "", "domain": "d"})):
        redis.lists.setdefault(key, []).insert(0, junk)

    assert [await hints.take_hint(redis, "acme", timeout_seconds=1) for _ in range(4)] == [None] * 4
