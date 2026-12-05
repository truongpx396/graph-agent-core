"""The state behind an approval message (app/adapters/inbound/channels/slack/approvals.py, specs/030): one decision, an expiry that never acts, and a token that says nothing."""
import json

from app.adapters.inbound.channels.slack.approvals import ApprovalStore
from tests.adapters.inbound.channels.slack.fakes import FakeRedis


def make_store(ttl=900):
    redis = FakeRedis()
    return ApprovalStore(redis, ttl_seconds=ttl), redis  # type: ignore[arg-type]  # the fake covers the commands the store uses


async def create(store, **kwargs):
    args = {"user_id": "U1", "principal": "p-1", "thread_id": "t-1", "domain": "support", "approval_id": "ap-1", "text": "Escalate ticket 2"}
    return await store.create(**{**args, **kwargs})


async def test_a_pause_is_shown_to_a_person_once_while_its_message_is_live():
    store, _ = make_store()

    first = await create(store)
    again = await create(store)

    assert first is not None and again is None


async def test_another_pause_of_the_same_conversation_or_another_person_is_its_own_message():
    store, _ = make_store()
    await create(store)

    assert await create(store, approval_id="ap-2") is not None
    assert await create(store, user_id="U2") is not None


async def test_the_first_click_claims_the_approval_and_nobody_else_can():
    store, _ = make_store()
    pending = await create(store)

    assert await store.claim(pending.token) is True
    assert await store.claim(pending.token) is False


async def test_a_claim_the_door_refused_is_given_back_so_the_person_can_click_again():
    store, _ = make_store()
    pending = await create(store)
    await store.claim(pending.token)

    await store.release(pending.token)

    assert await store.claim(pending.token) is True


async def test_the_record_remembers_which_message_carries_the_buttons_and_keeps_its_lifetime():
    store, redis = make_store(ttl=900)
    pending = await create(store)
    redis.ttls[f"slack:approval:{pending.token}"] = 120  # some of its lifetime has gone

    attached = await store.attach_message(pending, "D1", "1700.01")
    found = await store.get(pending.token)

    assert (found.channel, found.ts) == ("D1", "1700.01") and found == attached
    assert redis.ttls[f"slack:approval:{pending.token}"] == 120, "attaching the message must not give the approval a new life"


async def test_a_record_that_expired_is_nothing_and_a_token_nobody_made_is_nothing():
    store, redis = make_store()
    pending = await create(store)
    del redis.kv[f"slack:approval:{pending.token}"]  # what Redis does at the end of the TTL

    assert await store.get(pending.token) is None
    assert await store.get("guess") is None


async def test_a_record_that_cannot_be_read_is_nothing():
    store, redis = make_store()
    redis.kv["slack:approval:junk"] = "not json"
    redis.kv["slack:approval:odd"] = json.dumps({"token": "odd"})

    assert await store.get("junk") is None and await store.get("odd") is None


async def test_a_message_that_could_not_be_shown_leaves_nothing_behind_and_the_pause_can_be_announced_again():
    store, redis = make_store()
    pending = await create(store)

    await store.forget(pending)

    assert await store.get(pending.token) is None
    assert await create(store) is not None
    assert not any(key.startswith("slack:approval-claim:") for key in redis.kv)


async def test_a_finished_approval_is_forgotten_but_the_pause_is_not_announced_again():
    store, _ = make_store()
    pending = await create(store)
    await store.claim(pending.token)

    await store.finish(pending)

    assert await store.get(pending.token) is None
    assert await create(store) is None, "the same pause, answered a moment ago, must not come back as a new message"
    assert await store.claim(pending.token) is False, "a late duplicate click still finds the claim taken"


async def test_the_token_is_random_and_does_not_contain_what_is_being_approved():
    store, _ = make_store()
    one = await create(store)
    two = await create(store, approval_id="ap-2")

    assert one.token != two.token and len(one.token) >= 20
    assert "ticket" not in one.token and "t-1" not in one.token
