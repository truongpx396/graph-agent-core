"""A system run's opening is the server's instruction to the agent, not a question: nothing searches documents or the answer cache with it (pattern 164).

Found live (Langfuse trace 89f13d19, a mail complaint run): `retrieve_context` searched the documents with the opening, whose words ("skill",
"skill_search", "approver") matched a page about another product's skills, and that page went into the run's context. The answer cache took the opening
for the conversation's first question too: two runs of one playbook differ only in their reference, so a run that ended without a write would have had
its answer handed to the next item's run, with no tool run for it.
"""
from langchain_core.messages import AIMessage, HumanMessage

from app.agent.graph.cache import (
    make_graph_node_check_semantic_cache,
    make_graph_node_write_semantic_cache,
)
from app.agent.graph.messages import is_system_run_opening
from app.agent.graph.retrieval import make_graph_node_retrieve_context
from app.core import metrics
from app.core.system_runs import first_message
from tests.agent.fakes import cfg
from tests.conftest import TEST_CTX, metric_value

OPENING = first_message("mail-customer-complaint", "mp4864f0dd76cbccf7e65f76ed82e2ab", ("needs_reply", "unknown_sender"))
ANOTHER = first_message("mail-customer-complaint", "mp0000000000000000000000000000aa", ("needs_reply", "unknown_sender"))


class _Cache:
    """Answers any question it is asked with what it was last given: the worst a similarity lookup could do with two near-identical openings."""

    def __init__(self):
        self.stored: list[str] = []
        self.asked: list[str] = []

    async def get(self, ctx, query, scope=None):
        self.asked.append(query)
        return ("The other item's answer.", []) if self.stored else None

    async def set(self, ctx, query, answer, citations, scope=None):
        self.stored.append(query)


def test_an_opening_is_recognised_and_a_person_quoting_part_of_one_is_not():
    assert is_system_run_opening(OPENING)
    assert not is_system_run_opening("find the mail-customer-complaint skill with skill_search")
    assert not is_system_run_opening("What is our refund window?")


async def test_the_opening_is_not_searched_for_documents():
    calls: list[str] = []

    async def search(query, ctx):
        calls.append(query)
        return "[1] a page about another product's skills", [{"marker": "[1]", "text": "skills"}]

    before = metric_value(metrics.agent_context_retrieval_skipped_total, reason="system_run")
    result = await make_graph_node_retrieve_context(search)({"messages": [HumanMessage(content=OPENING)], "ctx": TEST_CTX})

    assert calls == []  # recorded, not raised: the node's broad except would swallow an AssertionError
    assert result == {"context": "", "citations": [], "context_anchor_index": 0}
    assert metric_value(metrics.agent_context_retrieval_skipped_total, reason="system_run") == before + 1


async def test_a_persons_message_later_in_the_runs_conversation_is_searched():
    calls: list[str] = []

    async def search(query, ctx):
        calls.append(query)
        return "", []

    messages = [HumanMessage(content=OPENING), AIMessage(content="A ticket is proposed."), HumanMessage(content="What is our refund window for damaged goods?")]
    await make_graph_node_retrieve_context(search)({"messages": messages, "ctx": TEST_CTX})

    assert len(calls) == 1 and "refund window" in calls[0]


async def test_the_opening_neither_reads_nor_writes_the_answer_cache():
    cache = _Cache()
    write = make_graph_node_write_semantic_cache(cache.set, {"read_mail": "read_only"})
    check = make_graph_node_check_semantic_cache(cache.get)
    before = metric_value(metrics.agent_semantic_cache_skipped_total, op="write", reason="system_run")

    # The first run ended with a draft and no write: an answer the cache would otherwise keep under its opening.
    stored = await write({"messages": [HumanMessage(content=OPENING), AIMessage(content="Draft reply for the team.")], "ctx": TEST_CTX}, cfg("sysrun:a"))
    cache.stored.append("seeded anyway")  # as if an older build had stored it
    looked = await check({"messages": [HumanMessage(content=ANOTHER)], "ctx": TEST_CTX}, cfg("sysrun:b"))

    assert stored == {"cache_write": "skipped_system_run"}
    assert looked == {"cache_lookup": "skipped_system_run"}, "another item's run is never handed that answer"
    assert cache.asked == [] and cache.stored == ["seeded anyway"]
    assert metric_value(metrics.agent_semantic_cache_skipped_total, op="write", reason="system_run") == before + 1
