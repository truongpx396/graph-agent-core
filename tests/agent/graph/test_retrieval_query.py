"""Which questions are searched together with the one before (RETRIEVAL_AND_MODEL_PATTERNS.md 132).

The rule used to be "four content words or fewer". Found live: a new "who is <name>?" was glued to an unrelated question about building agents, and
the search returned a book about them instead of the page about that person; the follow-up after it ("is he suitable for ...?") was long enough to be
searched alone and never found that page at all. These are examples, not a measurement; the pattern records that.
"""
import pytest
from langchain_core.messages import HumanMessage

from app.agent.graph.messages import retrieval_query

PREVIOUS = HumanMessage(content="how to build a good production grade agent ?")


@pytest.mark.parametrize(
    "question",
    [
        "is she a good fit for the platform team or the data team?",
        "how about Qdrant do you know it ?",
        "pls be more the detailed",
        "can you explain that?",
        "does it apply to them?",
        "what about contractors?",
        "which one?",
        "and the price?",
        "for managers?",
        "any examples?",
        "tell me more",
        "why?",
        "how so?",
        "yes please",
        "",  # an image with no text
    ],
)
def test_a_question_that_points_back_is_searched_with_the_previous_one(question):
    assert retrieval_query(question, PREVIOUS) == f"{PREVIOUS.content} {question}"


@pytest.mark.parametrize(
    "question",
    [
        "who is Priya ?",
        "what is a checkpointer?",
        "refund policy?",
        "who works in engineering?",
        "support hours?",
        "how do I reset my password?",
        "is there a refund policy?",
        "list open incidents",
        "calculate 15% of 2450",
        "What happens to alerts that do not require action?",  # long enough to name what "that" stands for
        "How long does it take to receive the export after the request?",
        "ai là trưởng nhóm?",  # no English cue, and not "only filler words" either, though the ASCII word list sees almost nothing in it
    ],
)
def test_a_new_question_is_searched_on_its_own_however_short(question):
    assert retrieval_query(question, PREVIOUS) == question


def test_the_first_question_is_searched_on_its_own():
    assert retrieval_query("why?", None) == "why?"
