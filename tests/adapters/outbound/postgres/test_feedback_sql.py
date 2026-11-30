"""The statement `PgFeedbackStore.record` runs (PRODUCTION_REVIEW.md R28): an upsert keyed by tenant, person, thread and answer that says whether it inserted."""
from contextlib import asynccontextmanager

import pytest

from app.adapters.outbound.postgres import feedback as pg_feedback


class _Cursor:
    def __init__(self, row):
        self._row = row

    async def fetchone(self):
        return self._row


class _Connection:
    def __init__(self, row):
        self.calls = []
        self._row = row

    async def execute(self, sql, params=()):
        self.calls.append((" ".join(sql.split()), tuple(params)))
        return _Cursor(self._row)


@pytest.mark.parametrize(("row", "expected"), [((True,), True), ((False,), False), (None, False)])
async def test_it_reports_whether_the_row_was_new(monkeypatch, row, expected):
    connection = _Connection(row)

    @asynccontextmanager
    async def get_connection():
        yield connection

    monkeypatch.setattr(pg_feedback, "get_connection", get_connection)

    result = await pg_feedback.PgFeedbackStore().record(
        tenant="acme", principal="alice", domain="ecorp", thread_id="t1", answer_ref="message:1", rating="up", comment="c", request_id="r1"
    )

    assert result is expected
    ((sql, params),) = connection.calls
    assert params == ("acme", "alice", "t1", "message:1", "ecorp", "r1", "up", "c")
    assert "ON CONFLICT (tenant, principal, thread_id, answer_ref) DO UPDATE" in sql and "RETURNING (xmax = 0)" in sql
    assert "COALESCE(EXCLUDED.request_id, chat_feedback.request_id)" in sql, "a rating that names no request id keeps the one an earlier rating gave"


@pytest.mark.parametrize(("method", "verb"), [("ratings", "SELECT answer_ref, rating FROM chat_feedback"), ("delete_thread", "DELETE FROM chat_feedback")])
async def test_reading_and_deleting_a_conversations_ratings_are_scoped_to_tenant_and_person(monkeypatch, method, verb):
    class _Rows:
        async def fetchall(self):
            return [("id:a1", "up")]

    calls = []

    class _Recording:
        async def execute(self, sql, params=()):
            calls.append((" ".join(sql.split()), tuple(params)))
            return _Rows()

    @asynccontextmanager
    async def get_connection():
        yield _Recording()

    monkeypatch.setattr(pg_feedback, "get_connection", get_connection)

    result = await getattr(pg_feedback.PgFeedbackStore(), method)("acme", "alice", "t1")

    assert result == ({"id:a1": "up"} if method == "ratings" else None)
    ((sql, params),) = calls
    assert sql.startswith(verb) and sql.endswith("WHERE tenant = %s AND principal = %s AND thread_id = %s")
    assert params == ("acme", "alice", "t1")


async def test_the_default_suite_cannot_reach_the_ratings_table():
    """Reading a transcript and deleting a conversation both touch ratings, so an unguarded adapter let a hermetic run query a developer's database."""
    with pytest.raises(Exception, match="not available in this test session"):
        await pg_feedback.PgFeedbackStore().ratings("acme", "alice", "t1")
