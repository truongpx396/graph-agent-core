"""`PgUnansweredStore` against a REAL Postgres (RETRIEVAL_AND_MODEL_PATTERNS.md 222): the grouping, the boundaries and the settling are the statements', which a fake connection
can only echo. Self-skips (never fails) without Docker, like every `integration` test."""
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from app.adapters.outbound.postgres import unanswered as pg
from tests.containers import ensure_postgres
from tests.integration.schema_reapply import reapply

pytestmark = pytest.mark.integration


@pytest.fixture
def appdata_url() -> str:
    return ensure_postgres()["appdata_database_url"]  # a sync fixture: the helper runs its own loop, which an async one could not


@pytest.fixture
async def connect(monkeypatch, appdata_url):
    await reapply(appdata_url, "51-unanswered-questions.sql")
    await reapply(appdata_url, "51-unanswered-questions.sql")  # re-runnable: every `up` and release applies it again

    @asynccontextmanager
    async def get_connection():
        async with await psycopg.AsyncConnection.connect(appdata_url, autocommit=True) as conn:
            yield conn

    monkeypatch.setattr(pg, "get_connection", get_connection)
    return get_connection


@pytest.fixture
def tenant() -> str:
    return f"tenant-{uuid.uuid4().hex[:8]}"


STORE = pg.PgUnansweredStore()


async def _record(tenant, message, **more):
    row = {"principal": "ana", "domain": "support", "thread_id": "t1", "question": "Refund policy?", "key": "policy refund", "searched_for": None, "reason": "nothing_found", "keep_days": 90}
    return await STORE.record(**{"tenant": tenant, "message_id": message, **row, **more})


async def _age(connect, tenant, message, days):
    async with connect() as conn:
        await conn.execute("UPDATE unanswered_questions SET asked_at = now() - make_interval(days => %s) WHERE tenant = %s AND message_id = %s", (days, tenant, message))


async def _open(tenant, domains=("support",)):
    return await STORE.list_open(tenant, domains, 90, 300)


async def test_one_wording_is_counted_over_people_with_its_latest_words_and_its_usual_reason(connect, tenant):
    assert await _record(tenant, "m1", searched_for="refund rules") is True
    assert await _record(tenant, "m1") is False, "the same answer is one question"
    await _record(tenant, "m2", principal="lee", reason="incomplete")
    await _record(tenant, "m3", principal="lee", reason="incomplete", question="refund policy")
    await _record(tenant, "m4", question="Export?", key="export")
    await _age(connect, tenant, "m1", 2)
    await _age(connect, tenant, "m2", 1)

    first, second = await _open(tenant)

    assert (first.question, first.times, first.people, first.reason, first.searched_for) == ("refund policy", 3, frozenset({"ana", "lee"}), "incomplete", "refund rules")
    assert datetime.now(UTC) - first.last_asked < timedelta(minutes=5)
    assert (second.key, second.times) == ("export", 1)


async def test_another_tenant_another_domain_and_an_old_question_are_not_listed(connect, tenant):
    await _record(tenant, "m1", domain="sales")
    await _record(f"{tenant}-other", "m1")
    await _record(tenant, "m2")
    await _age(connect, tenant, "m2", 91)

    assert await _open(tenant) == []
    assert await _open(tenant, ()) == []
    await _record(tenant, "m3")
    async with connect() as conn:
        cur = await conn.execute("SELECT message_id FROM unanswered_questions WHERE tenant = %s ORDER BY message_id", (tenant,))
        assert await cur.fetchall() == [("m1",), ("m3",)], "a write forgets this tenant's old ones"


async def test_settling_takes_what_was_seen_and_undoing_it_does_not_reopen_an_older_settling(connect, tenant):
    await _record(tenant, "m1")
    await _record(f"{tenant}-other", "m1")
    seen = (await _open(tenant))[0].last_asked
    assert await STORE.settle(f"{tenant}-other", "sales", ["policy refund"], seen, settled=True) == 0, "another domain's"
    assert await STORE.settle(tenant, "support", ["policy refund"], seen, settled=True) == 1
    async with connect() as conn:
        await conn.execute("UPDATE unanswered_questions SET settled_at = now() - interval '1 day' WHERE tenant = %s", (tenant,))
    await _record(tenant, "m2")
    [again] = await _open(tenant)
    assert again.times == 1, "asked again, it comes back, counted from now"

    await _record(tenant, "m3")
    assert await STORE.settle(tenant, "support", ["policy refund"], again.last_asked, settled=True) == 1, "m3 was asked after the list was read"
    assert await STORE.settle(tenant, "support", ["policy refund"], again.last_asked, settled=False) == 1, "m2 and not m1, settled a day ago"
    assert (await _open(tenant))[0].times == 2
    assert len(await _open(f"{tenant}-other")) == 1, "nothing here touched the other tenant"


async def test_only_a_rated_question_is_withdrawn_and_all_go_with_the_conversation(connect, tenant):
    await _record(tenant, "m1", reason="not_helpful")
    await _record(tenant, "m2")
    await _record(tenant, "m3", thread_id="t2")
    await STORE.withdraw(tenant, "t1", "m1")
    await STORE.withdraw(tenant, "t1", "m2")
    assert (await _open(tenant))[0].times == 2

    await STORE.delete_thread(tenant, "t1")
    await STORE.delete_thread(tenant, "t1")  # idempotent

    assert (await _open(tenant))[0].times == 1
