"""The one estimate `compact_history` and the context meter share, and what a model call adds to the per-turn limit (patterns 10 and 13)."""
import base64

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import ValidationError

from app.agent.graph import context_tokens
from app.agent.graph.compaction import _messages_to_trim
from app.agent.graph.context_tokens import (
    IMAGE_TOKENS,
    context_usage,
    text_tokens,
    token_counts,
    tokens_against_budget,
)
from app.core.config import (
    CONTEXT_WINDOW_TOKENS,
    HISTORY_TOKEN_CEILING,
    HISTORY_TOKEN_FLOOR,
    STALE_TOOL_RESULT_MAX_CHARS,
    Settings,
)

_LONG = "a crawled page " * (STALE_TOOL_RESULT_MAX_CHARS // 10)


def test_the_default_budgets():
    assert (CONTEXT_WINDOW_TOKENS, HISTORY_TOKEN_CEILING, HISTORY_TOKEN_FLOOR) == (300_000, 250_000, 10_000)
    assert Settings.model_fields["max_tokens_per_turn"].default == 100_000


@pytest.mark.parametrize("values", [{"history_token_floor": 250_000}, {"history_token_ceiling": 300_001}])
def test_budgets_out_of_order_stop_the_process(values):
    with pytest.raises(ValidationError, match="HISTORY_TOKEN_FLOOR must be below"):
        Settings(_env_file=None, **values)


def test_an_attached_image_is_not_counted_as_its_data_uri():
    """Counted as text, one 300 KB picture was 286,000 tokens: past the ceiling, so the next turn summarized the whole conversation away."""
    uri = "data:image/png;base64," + base64.b64encode(b"x" * 300_000).decode()
    message = HumanMessage(content=[{"type": "text", "text": "what is this"}, {"type": "image_url", "image_url": {"url": uri}}])

    assert token_counts([message]) == [text_tokens("what is this") + IMAGE_TOKENS]


def test_text_that_quotes_a_special_token_is_counted_not_raised():
    assert token_counts([HumanMessage(content="what does <|endoftext|> mean?")])[0] > 0


def test_the_arguments_of_a_tool_call_are_counted():
    call = AIMessage(content="", tool_calls=[{"name": "run_in_sandbox", "args": {"code": "print(1)\n" * 200}, "id": "c1"}])

    assert token_counts([call])[0] > 400


def test_each_message_is_encoded_once_however_many_turns_are_tried(monkeypatch):
    """Re-encoding every candidate tail took 2.3 s on 265,000 tokens of history."""
    messages = []
    for i in range(50):
        messages += [HumanMessage(content=f"question {i}", id=f"h{i}"), AIMessage(content="answer " * 20, id=f"a{i}")]
    encoded = []
    monkeypatch.setattr(context_tokens, "text_tokens", lambda text: encoded.append(text) or len(text.split()))

    assert _messages_to_trim(messages, ceiling=100, floor=50)
    assert len(encoded) == len(messages)


def _thread() -> list:
    return [
        HumanMessage(content="load the skill and read the page", id="h1"),
        AIMessage(content="", tool_calls=[{"name": "use_skill", "args": {"name": "x"}, "id": "c1"}, {"name": "crawl_page", "args": {}, "id": "c2"}], id="a1"),
        ToolMessage(content="do these steps", name="use_skill", tool_call_id="c1", id="t1"),
        ToolMessage(content=_LONG, name="crawl_page", tool_call_id="c2", id="t2"),
        AIMessage(content="done", id="a2"),
    ]


def test_the_breakdown_puts_each_part_where_it_belongs_and_adds_up():
    values = {
        "messages": [SystemMessage(content="[1 earlier turn summarized]"), *_thread()],
        "context": "a retrieved document",
        "history_summary": "they asked about refunds",
        "context_overhead": {"system_prompt": 700, "tools": 2_500},
    }

    usage = context_usage(values)

    assert (usage["window_tokens"], usage["compact_at_tokens"]) == (CONTEXT_WINDOW_TOKENS, HISTORY_TOKEN_CEILING)
    assert (usage["system_prompt_tokens"], usage["tools_tokens"]) == (700, 2_500)
    assert usage["skill_tokens"] == text_tokens("do these steps")
    assert usage["tool_result_tokens"] == text_tokens(_LONG)
    assert usage["message_tokens"] > 0
    assert usage["retrieved_tokens"] == text_tokens("a retrieved document")
    assert usage["summary_tokens"] == text_tokens("they asked about refunds")
    parts = ("system_prompt", "tools", "message", "tool_result", "skill", "retrieved", "summary")
    assert usage["used_tokens"] == sum(usage[f"{part}_tokens"] for part in parts)


def test_an_earlier_turns_long_result_counts_as_the_note_that_is_sent():
    usage = context_usage({"messages": [*_thread(), HumanMessage(content="and now?", id="h2")]})

    assert 0 < usage["tool_result_tokens"] < 40


def test_what_no_model_call_has_recorded_is_unknown_not_zero():
    usage = context_usage({"messages": []})

    assert usage["system_prompt_tokens"] is None and usage["tools_tokens"] is None and usage["used_tokens"] == 0


def _usage(prompt: int, reply: int) -> dict:
    return {"input_tokens": prompt, "output_tokens": reply, "total_tokens": prompt + reply}


@pytest.mark.parametrize(
    ("usage", "previous", "counted"),
    [
        (_usage(200_000, 50), 0, 50),  # the first call: the history is not new
        (_usage(204_000, 80), 200_000, 4_080),  # a tool result came back
        (_usage(190_000, 80), 200_000, 80),  # the prompt shrank (a block taken back): never negative
        ({"input_tokens": 100, "output_tokens": 10, "total_tokens": 400}, 0, 300),  # reasoning tokens a provider reports only in the total
        ({"total_tokens": 900}, 0, 900),  # no prompt size: count it all, so the limit still stops
        ({}, 500, 0),
    ],
)
def test_what_a_call_adds_to_the_turn_limit(usage, previous, counted):
    assert tokens_against_budget(usage, previous, count_resent=False) == counted


def test_a_nested_run_counts_every_call_whole():
    assert tokens_against_budget(_usage(5_000, 100), 4_000, count_resent=True) == 5_100
