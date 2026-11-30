"""`feedback.record_answer_feedback` (`app/agent/runtime/feedback.py`, PRODUCTION_REVIEW.md R28; RUNTIME_PATTERNS.md 129): a person rates one answer, advisorily.

Ownership is the boundary (nothing is written for a conversation the caller does not own, and it reads as not found); the rating is one row per person per answer, replaced
by a later one and counted once; the comment is bounded and never logged; and the trace it is put on is the one noted on the answer, never one the caller names."""
import logging
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.agent.graph.messages import ANSWER_TRACE_KEY
from app.agent.runtime import core as runtime_module
from app.agent.runtime import feedback
from app.core import llm_tracing, metrics
from app.ports.outbound.feedback import feedback_store
from app.ports.outbound.sessions import session_store
from tests.conftest import TEST_CTX, metric_value
from tests.fakes.feedback import InMemoryFeedbackStore
from tests.fakes.sessions import InMemorySessionStore

TENANT, PRINCIPAL = TEST_CTX["tenant"], TEST_CTX["principal"]


class _Conversation:
    """The stored messages of thread "mine", as `graph.aget_state` returns them."""

    def __init__(self):
        self.messages: list = []
        self.fail: Exception | None = None

    async def aget_state(self, cfg):
        if self.fail is not None:
            raise self.fail
        return SimpleNamespace(values={"messages": list(self.messages)})


class _Langfuse:
    def __init__(self):
        self.scores: list[dict] = []

    def score(self, **fields):
        self.scores.append(fields)


@pytest.fixture
def conversation(monkeypatch):
    graph = _Conversation()

    async def init_graph_async():
        return graph

    monkeypatch.setattr(runtime_module, "init_graph_async", init_graph_async)
    return graph


@pytest.fixture
def langfuse(monkeypatch):
    client = _Langfuse()
    monkeypatch.setattr(llm_tracing, "get_langfuse", lambda: client)
    return client


def _answer(ident, trace="trace-a", text="Thirty days."):
    return AIMessage(content=text, id=ident, additional_kwargs={ANSWER_TRACE_KEY: trace} if trace else {})


@pytest.fixture
def world(conversation):
    sessions, store = InMemorySessionStore(), InMemoryFeedbackStore()
    sessions.add("mine", tenant=TENANT, principal=PRINCIPAL)
    sessions.add("theirs", tenant=TENANT, principal="someone-else")
    with session_store.overriding(sessions), feedback_store.overriding(store):
        yield store


async def _rate(thread="mine", **kwargs):
    kwargs.setdefault("rating", "up")
    kwargs.setdefault("message_index", 1)
    return await feedback.record_answer_feedback(TEST_CTX, thread, "ecorp", **kwargs)


async def test_a_rating_of_the_callers_own_conversation_is_stored_with_its_tenant_and_person(world):
    assert await _rate(rating="down", comment="Wrong refund window.") is True

    assert world.rows == {(TENANT, PRINCIPAL, "mine", "message:1"): {"domain": "ecorp", "rating": "down", "comment": "Wrong refund window.", "request_id": None}}


async def test_another_persons_conversation_and_an_unknown_one_are_not_found_and_nothing_is_written(world):
    assert await _rate("theirs") is False
    assert await _rate("never-existed") is False
    assert await feedback.record_answer_feedback(None, "mine", "ecorp", rating="up", message_index=1) is False

    assert world.rows == {}


async def test_another_domain_is_not_found_either(world):
    assert await feedback.record_answer_feedback(TEST_CTX, "mine", "sales", rating="up", message_index=1) is False
    assert world.rows == {}


async def test_the_answer_is_identified_by_its_message_index_else_its_request_id(world):
    await _rate(message_index=3)
    await _rate(message_index=None, request_id="req-9")

    assert {key[3] for key in world.rows} == {"message:3", "request:req-9"}


async def test_when_both_are_given_the_message_index_wins_so_rating_the_same_answer_both_ways_is_one_row(world):
    await _rate(message_index=3, request_id="req-9", rating="up")
    await _rate(message_index=3, request_id=None, rating="down")

    assert len(world.rows) == 1
    assert world.rows[(TENANT, PRINCIPAL, "mine", "message:3")]["rating"] == "down"
    assert world.rows[(TENANT, PRINCIPAL, "mine", "message:3")]["request_id"] == "req-9", "the request id the first rating named is kept"


async def test_an_answer_that_is_not_identified_is_an_error_not_a_guess(world):
    with pytest.raises(ValueError, match="message_index or its request_id"):
        await _rate(message_index=None, request_id=None)

    assert world.rows == {}


async def test_rating_the_same_answer_again_replaces_the_rating_and_counts_once(world):
    before = {r: metric_value(metrics.agent_feedback_total, rating=r) for r in ("up", "down")}

    await _rate(rating="up", comment="good")
    await _rate(rating="down", comment="on reflection, no")

    assert len(world.rows) == 1
    (row,) = world.rows.values()
    assert (row["rating"], row["comment"]) == ("down", "on reflection, no")
    assert metric_value(metrics.agent_feedback_total, rating="up") == before["up"] + 1
    assert metric_value(metrics.agent_feedback_total, rating="down") == before["down"], "a changed mind is not a second vote"


async def test_two_different_answers_are_two_ratings(world):
    await _rate(message_index=1)
    await _rate(message_index=3)

    assert len(world.rows) == 2


async def test_a_comment_is_trimmed_bounded_and_an_empty_one_is_none(world):
    await _rate(message_index=1, comment="   spaced   ")
    await _rate(message_index=2, comment="   ")
    await _rate(message_index=3, comment="x" * (feedback.COMMENT_MAX_CHARS + 500))

    comments = {key[3]: row["comment"] for key, row in world.rows.items()}
    assert comments["message:1"] == "spaced" and comments["message:2"] is None
    assert len(comments["message:3"]) == feedback.COMMENT_MAX_CHARS


async def test_the_comment_is_never_logged(world, caplog):
    with caplog.at_level(logging.DEBUG):
        await _rate(comment="my password is hunter2")

    assert "hunter2" not in caplog.text


async def test_a_store_that_is_down_raises_instead_of_pretending_the_rating_was_kept(world):
    world.fail = ConnectionError("appdata went away")

    with pytest.raises(ConnectionError):
        await _rate()


# --- the answer's trace ---------------------------------------------------------------------------------------------------------------------------


async def test_a_rating_scores_the_trace_noted_on_the_answer_with_its_comment(world, conversation, langfuse):
    conversation.messages = [HumanMessage(content="refunds?", id="u1"), _answer("a1")]

    await _rate(message_index=None, message_id="a1", rating="down", comment="Wrong refund window.")

    (score,) = langfuse.scores
    assert (score["trace_id"], score["name"], score["value"], score["data_type"], score["comment"]) == ("trace-a", "user-feedback", 0.0, "BOOLEAN", "Wrong refund window.")
    assert {key[3] for key in world.rows} == {"id:a1"}
    assert PRINCIPAL not in score["id"] and TENANT not in score["id"]


async def test_a_secret_in_the_comment_is_scrubbed_before_it_leaves_and_kept_as_written_here(world, conversation, langfuse):
    conversation.messages = [_answer("a1")]
    comment = "it printed password: hunter2horse"

    await _rate(message_index=None, message_id="a1", comment=comment)

    assert langfuse.scores[0]["comment"] == "it printed [REDACTED]"
    assert [row["comment"] for row in world.rows.values()] == [comment]


async def test_changing_a_rating_replaces_the_score_and_clears_the_old_comment(world, conversation, langfuse):
    conversation.messages = [_answer("a1")]

    await _rate(message_index=None, message_id="a1", rating="down", comment="no")
    await _rate(message_index=None, message_id="a1", rating="up")

    first, second = langfuse.scores
    assert first["id"] == second["id"]
    assert (second["value"], second["comment"]) == (1.0, ""), '"" and not None: a v2 server keeps the old comment of a score sent again without one'


async def test_two_answers_are_two_scores(world, conversation, langfuse):
    conversation.messages = [_answer("a1"), HumanMessage(content="and?", id="u2"), _answer("a2", trace="trace-b")]

    await _rate(message_index=None, message_id="a1")
    await _rate(message_index=None, message_id="a2")

    assert [score["trace_id"] for score in langfuse.scores] == ["trace-a", "trace-b"]
    assert len({score["id"] for score in langfuse.scores}) == 2


async def test_an_answer_named_by_its_place_is_stored_under_its_id(world, conversation, langfuse):
    """A place moves when older messages are compacted away; the same answer rated by place and then by id must stay one rating."""
    conversation.messages = [HumanMessage(content="refunds?", id="u1"), _answer("a1")]

    await _rate(message_index=1)
    conversation.messages = conversation.messages[1:]  # compacted: the answer is now at place 0
    await _rate(message_index=None, message_id="a1", rating="down")

    assert [(key[3], row["rating"]) for key, row in world.rows.items()] == [("id:a1", "down")]


@pytest.mark.parametrize("named", ["u1", "never-existed"], ids=["the person's own message", "an unknown id"])
async def test_what_is_not_an_answer_scores_no_trace(world, conversation, langfuse, named):
    conversation.messages = [HumanMessage(content="refunds?", id="u1", additional_kwargs={ANSWER_TRACE_KEY: "trace-a"}), _answer("a1")]

    assert await _rate(message_index=None, message_id=named) is True

    assert langfuse.scores == [] and len(world.rows) == 1


async def test_an_answer_with_no_trace_noted_keeps_its_rating(world, conversation, langfuse):
    conversation.messages = [_answer("a1", trace=None)]
    before = metric_value(metrics.agent_feedback_trace_total, outcome="no_trace")

    assert await _rate(message_index=None, message_id="a1") is True

    assert langfuse.scores == [] and len(world.rows) == 1
    assert metric_value(metrics.agent_feedback_trace_total, outcome="no_trace") == before + 1


async def test_a_conversation_that_cannot_be_read_still_keeps_the_rating(world, conversation, langfuse):
    conversation.fail = ConnectionError("checkpoint database away")
    before = metric_value(metrics.agent_feedback_trace_total, outcome="lookup_failed")

    assert await _rate(message_index=None, message_id="a1") is True

    assert {key[3] for key in world.rows} == {"id:a1"} and langfuse.scores == []
    assert metric_value(metrics.agent_feedback_trace_total, outcome="lookup_failed") == before + 1


async def test_another_persons_conversation_scores_nothing(world, conversation, langfuse):
    conversation.messages = [_answer("a1")]

    assert await _rate("theirs", message_index=None, message_id="a1") is False

    assert langfuse.scores == []


async def test_the_ratings_of_a_conversation_come_back_by_message_id(world, conversation):
    conversation.messages = [_answer("a1"), HumanMessage(content="and?", id="u2"), _answer("a2")]
    await _rate(message_index=None, message_id="a1", rating="down")
    await _rate(message_index=None, message_id="a2", rating="up")
    await _rate(message_index=None, request_id="req-1")  # names no message, so it marks none

    assert await feedback.ratings_by_message(TEST_CTX, "mine") == {"a1": "down", "a2": "up"}


async def test_ratings_that_cannot_be_read_are_none_rather_than_an_error(world):
    world.fail = ConnectionError("appdata away")
    before = metric_value(metrics.agent_feedback_ratings_unread_total)

    assert await feedback.ratings_by_message(TEST_CTX, "mine") == {}
    assert metric_value(metrics.agent_feedback_ratings_unread_total) == before + 1


async def test_a_client_without_keys_is_not_counted_as_queued(world, conversation, langfuse):
    """The SDK without keys still hands out trace ids and silently drops every score."""
    langfuse.enabled = False
    conversation.messages = [_answer("a1")]
    before = {o: metric_value(metrics.agent_feedback_trace_total, outcome=o) for o in ("queued", "no_trace")}

    await _rate(message_index=None, message_id="a1")

    assert langfuse.scores == [] and len(world.rows) == 1
    assert metric_value(metrics.agent_feedback_trace_total, outcome="queued") == before["queued"]
    assert metric_value(metrics.agent_feedback_trace_total, outcome="no_trace") == before["no_trace"] + 1
