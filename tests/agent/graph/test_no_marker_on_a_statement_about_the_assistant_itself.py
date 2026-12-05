"""Regression test for Langfuse trace `3c4fefd2` (2026-12-05): "send this msg to team channel" asked of the general assistant, which has no such tool.

The model answered "I cannot send messages to team channels." with no marker. `graph_node_check_output` then put `[13]` on it: a passage about how another product's agents
message people, retrieved by a second search that found nothing about this agent. The sentence shares "channels", "messages" and "send" with that passage, and
`_uncited_citation_matches` takes shared words for attribution. A statement about the assistant's own limits is not something a document said, so it never gets a marker (and, being
judged by the same function, is never reported as "uncited" either: that would send a correct refusal back to the model).
"""
import pytest
from langchain_core.messages import AIMessage

from app.agent.graph.citations import (
    find_likely_uncited,
    insert_missing_citation_markers,
)
from tests import ecorp

# The chunk the trace's second `search_docs` returned as [13], as it came back (a PDF's extracted text, ragged edges and all).
PASSAGE_13 = {
    "marker": "[13]",
    "doc_id": "d13",
    "title": "Agent design: tools",
    "text": (
        "s.\nExternal Event Channels(connect_channel) push external events like new emails, API callbacks, or IM\nmessages to the Agent in real time. The Channel mechanism in "
        "PineClaw from the previous section is a typical\nimplementation.\nUser communication tools arise as communication channels between Agents and users diversify. "
        "Agents can send messages to a team channel or to a person, and a tool can trigger a push notification based on urgency."
    ),
    "score": 0.2,
}
REFUSAL = "I cannot send messages to team channels."


def test_the_trace_answer_is_left_without_a_marker():
    content, inserted = insert_missing_citation_markers(REFUSAL, [PASSAGE_13], [])

    assert (content, inserted) == (REFUSAL, [])
    assert find_likely_uncited(REFUSAL, [PASSAGE_13], []) == []


def test_through_the_check_the_user_sees_the_refusal_as_the_model_wrote_it():
    result = ecorp.graph_node_check_output({"messages": [AIMessage(content=REFUSAL, id="m1")], "citations": [PASSAGE_13]})

    # Nothing to repair, so the answer is not replaced (a replaced one carries the inserted marker), no source counts as used, and nothing is sent back to the model.
    assert "messages" not in result
    assert result["used_citations"] == [] and result["output_findings"] == {} and result["last_retry_reason"] is None


@pytest.mark.parametrize(
    "sentence",
    [
        "I cannot send messages to team channels.",
        "I can't send messages to team channels.",
        "I can’t send messages to team channels.",  # the curly apostrophe a model writes
        "I'm unable to send messages to team channels.",
        "I am not able to send messages to team channels.",
        "I don't have a tool to send messages to team channels.",
        "I do not have access to send messages to team channels.",
        "I couldn't send messages to team channels.",
        "Sorry, I cannot send messages to team channels.",
        "Unfortunately, I am unable to send messages to team channels.",
        "However, I can't send messages to team channels.",
        "[13] I cannot send messages to team channels.",
    ],
)
def test_a_statement_about_the_assistants_own_limits_gets_no_marker(sentence):
    content, inserted = insert_missing_citation_markers(sentence, [PASSAGE_13], [])

    assert (content, inserted) == (sentence, [])
    assert find_likely_uncited(sentence, [PASSAGE_13], []) == []


def test_only_the_refusal_is_skipped_a_faithful_sentence_beside_it_still_gets_its_marker():
    answer = "I cannot send messages to team channels. Agents can send messages to a team channel or to a person, and a tool can trigger a push notification."

    content, inserted = insert_missing_citation_markers(answer, [PASSAGE_13], [])

    assert [citation["marker"] for citation in inserted] == ["[13]"]
    assert content == "I cannot send messages to team channels. Agents can send messages to a team channel or to a person, and a tool can trigger a push notification [13]."


@pytest.mark.parametrize(
    "sentence",
    [
        "I found that agents can send messages to a team channel or to a person.",
        "Agents can send messages to a team channel or to a person.",
        "Agents cannot send messages to a team channel without a messaging tool, so a tool can trigger a push notification.",
    ],
)
def test_an_answer_that_is_not_the_assistant_speaking_of_its_limits_is_still_cited(sentence):
    """The skip is narrow: "I found that ..." and a third-party "Agents cannot ..." make claims from the document."""
    _, inserted = insert_missing_citation_markers(sentence, [PASSAGE_13], [])

    assert [citation["marker"] for citation in inserted] == ["[13]"]
