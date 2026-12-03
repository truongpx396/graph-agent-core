"""A greeting, thanks or goodbye is not searched for (RETRIEVAL_AND_MODEL_PATTERNS.md 136).

Found live (Langfuse trace `8f8e5688`): "hi" fetched a passage of a book that quotes "Hello, who are you?" (rerank score -0.055, far above the -8.0 floor)
and five memories with it, which the search returns whether or not they relate. These are examples, not a measurement; the pattern records that.
"""
import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.agent.graph.messages import is_courtesy
from app.agent.graph.retrieval import make_graph_node_retrieve_context
from app.core import metrics
from tests.conftest import TEST_CTX, metric_value

NOTHING = {"context": "", "citations": [], "context_anchor_index": 0}


@pytest.mark.parametrize(
    "text",
    [
        "hi",
        "Hi!",
        "hello there",
        "hey team",
        "HELLO",
        "hi 👋",
        "thanks",
        "Thank you so much!",
        "thx",
        "many thanks",
        "good morning",
        "good night everyone",
        "see you later",
        "bye",
    ],
)
def test_a_message_that_is_only_a_greeting_thanks_or_goodbye_is_a_courtesy(text):
    assert is_courtesy(text)


@pytest.mark.parametrize(
    "text",
    [
        "",  # an image with no text
        "hi, who is Priya?",
        "hello world",
        "thanks, now what about the refund policy?",
        "thank you for the refund policy",
        "morning standup notes?",
        "what is a checkpointer?",
        # the words alone are not enough: a greeting word must be there
        "good",
        "see you",
        "a lot",
        # answers to a question the agent asked are not courtesies; retrieval_query still searches them with the previous question
        "yes please",
        "ok",
        "no",
        "sure",
        # another language fails open: it is searched
        "bonjour",
        "hola amigo",
        # long enough that it is a sentence, not a greeting
        "hi hi hi hi hi hi",
    ],
)
def test_anything_else_is_searched_as_before(text):
    assert not is_courtesy(text)


async def test_a_greeting_is_not_searched_and_leaves_the_turn_without_context():
    calls: list[str] = []

    async def search(query, ctx):
        calls.append(query)
        return "[1] noise", [{"marker": "[1]", "text": "noise"}]

    retrieve_context = make_graph_node_retrieve_context(search)
    result = await retrieve_context({"messages": [HumanMessage(content="hi")], "ctx": TEST_CTX})

    # Recorded, not raised: the node's broad `except Exception` would swallow an AssertionError and return the same empty dict.
    assert calls == []
    assert result == NOTHING


async def test_a_greeting_late_in_a_thread_is_not_glued_to_the_question_before_it():
    calls: list[str] = []

    async def search(query, ctx):
        calls.append(query)
        return "[1] noise", [{"marker": "[1]", "text": "noise"}]

    messages = [
        HumanMessage(content="What is a LangGraph checkpointer?"),
        AIMessage(content="It persists a snapshot of the graph's state [1]."),
        HumanMessage(content="thanks"),
    ]
    result = await make_graph_node_retrieve_context(search)({"messages": messages, "ctx": TEST_CTX})

    assert calls == []
    assert result == {"context": "", "citations": [], "context_anchor_index": 2}


async def test_a_skipped_search_is_counted_apart_from_a_degraded_one():
    async def search(query, ctx):
        raise AssertionError("not reached")

    skipped = metric_value(metrics.agent_context_retrieval_skipped_total, reason="courtesy")
    degraded = metric_value(metrics.agent_context_retrieval_degraded_total)
    await make_graph_node_retrieve_context(search)({"messages": [HumanMessage(content="hello")], "ctx": TEST_CTX})

    assert metric_value(metrics.agent_context_retrieval_skipped_total, reason="courtesy") == skipped + 1
    assert metric_value(metrics.agent_context_retrieval_degraded_total) == degraded


async def test_a_question_that_starts_with_a_greeting_is_still_searched():
    calls: list[str] = []

    async def search(query, ctx):
        calls.append(query)
        return "[1] Priya is in platform", [{"marker": "[1]", "text": "Priya is in platform"}]

    result = await make_graph_node_retrieve_context(search)(
        {"messages": [HumanMessage(content="hi, who is Priya?")], "ctx": TEST_CTX}
    )

    assert calls == ["hi, who is Priya?"]
    assert result["context"] == "[1] Priya is in platform"
