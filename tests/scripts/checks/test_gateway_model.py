"""`scripts/checks/gateway_model.py`: how the checks ask a hosted alias, and what they refuse to count."""
import json

import httpx
import pytest

from scripts.checks import gateway_model
from scripts.checks import toolcall_probe as tp

CALL = {"function": {"name": "query_employees", "arguments": {"department": "Engineering"}}}


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    monkeypatch.setattr(gateway_model, "WAITS_SECONDS", (0.0, 0.0))


def _reply(message: dict, *, status: int = 200, fallbacks: str = "0", group: str | None = None, model: str | None = None) -> httpx.Response:
    body = {"choices": [{"message": message, "finish_reason": "stop"}], "usage": {"completion_tokens": 7}}
    headers = {"x-litellm-attempted-fallbacks": fallbacks} | ({"x-litellm-model-group": group} if group else {}) | ({"x-litellm-model-name": model} if model else {})
    return httpx.Response(status, json=body, headers=headers)


def _client(*replies: httpx.Response, seen: list | None = None) -> httpx.Client:
    queue = list(replies)

    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append((str(request.url), json.loads(request.content)))
        return queue.pop(0)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_a_hosted_alias_is_asked_through_the_gateway_by_name_and_answered_in_ollamas_shape():
    seen: list = []
    tool_call = {"id": "c1", "type": "function", "function": {"name": "query_employees", "arguments": '{"department": "Engineering"}'}}
    client = _client(_reply({"content": None, "tool_calls": [tool_call]}), seen=seen)

    body = tp.chat(client, None, "chat", {}, [{"role": "user", "content": "who?"}], [{"type": "function"}])

    assert body["message"] == {"role": "assistant", "content": "", "tool_calls": [CALL]}
    assert (body["eval_count"], body["done_reason"]) == (7, "stop")
    url, sent = seen[0]
    assert url.endswith("/chat/completions") and sent["model"] == "chat" and sent["temperature"] == 0 and sent["tools"]


def test_a_replayed_call_and_its_result_carry_the_same_id():
    messages = gateway_model.to_openai(
        [
            {"role": "system", "content": "s"},
            {"role": "assistant", "content": "", "tool_calls": [CALL]},
            {"role": "tool", "content": "- Priya", "tool_name": "query_employees"},
        ]
    )

    call = messages[1]["tool_calls"][0]
    assert messages[2] == {"role": "tool", "tool_call_id": call["id"], "content": "- Priya"}
    assert json.loads(call["function"]["arguments"]) == CALL["function"]["arguments"]


def test_a_busy_provider_is_asked_again():
    client = _client(_reply({}, status=503), _reply({}, status=429), _reply({"content": "hi"}))

    assert gateway_model.chat(client, "chat", [{"role": "user", "content": "x"}])["message"]["content"] == "hi"


def test_the_fallback_models_answer_is_never_counted_as_the_alias_own():
    """The gateway answers `chat` with the local model when the hosted one refuses; the reply still says `model: chat`."""
    client = _client(*[_reply({"content": "from qwen"}, fallbacks="1") for _ in range(3)])

    with pytest.raises(SystemExit, match="fallback model"):
        gateway_model.chat(client, "chat", [{"role": "user", "content": "x"}])


def test_a_backup_keys_answer_is_the_aliases_own():
    """The same model on another key: LiteLLM counts the move as a fallback, and counting it as one made `make prompt-check` give up
    whenever the first key had spent its quota."""
    client = _client(_reply({"content": "hi"}, fallbacks="1", group="chat"))

    assert gateway_model.chat(client, "chat", [{"role": "user", "content": "x"}])["message"]["content"] == "hi"


def test_another_groups_answer_is_not_counted_even_if_no_move_is_counted():
    """A later call while every key is cooling down goes straight to the fallback."""
    client = _client(*[_reply({"content": "from qwen"}, group="chat-local") for _ in range(3)])

    with pytest.raises(SystemExit, match="fallback model"):
        gateway_model.chat(client, "chat", [{"role": "user", "content": "x"}])


def test_a_refused_request_is_not_repeated():
    client = _client(_reply({}, status=400))  # one reply only: a second request would raise IndexError

    with pytest.raises(SystemExit, match="HTTP 400"):
        gateway_model.chat(client, "chat", [{"role": "user", "content": "x"}])


def test_a_penalty_override_is_refused_for_a_hosted_alias(capsys):
    with pytest.raises(SystemExit):
        tp.main(["--repeat-penalty", "1.3"])
    assert "chat-local" in capsys.readouterr().err


def test_the_last_layer_of_an_alias_is_not_the_alias_though_it_answers_in_the_aliass_own_group():
    """Behind the three Google keys `chat` has a Groq deployment (order 4). LiteLLM puts it in the group `chat` and counts the move in `attempted-fallbacks`, exactly as for a
    backup key; only the deployment's name differs. Counted as `chat`, a probe run while Google was down would have scored gpt-oss-20b as the model the app runs."""
    client = _client(*[_reply({"content": "from groq"}, fallbacks="1", group="chat", model="groq/openai/gpt-oss-20b") for _ in range(3)])

    with pytest.raises(SystemExit, match="fallback model"):
        gateway_model.chat(client, "chat", [{"role": "user", "content": "x"}])


def test_a_google_key_answering_with_its_deployment_named_is_still_the_alias():
    client = _client(_reply({"content": "hi"}, fallbacks="1", group="chat", model="gemini/gemini-3.5-flash-lite"))

    assert gateway_model.chat(client, "chat", [{"role": "user", "content": "x"}])["message"]["content"] == "hi"


def test_an_alias_that_is_groq_itself_is_answered_by_groq():
    client = _client(_reply({"content": "hi"}, group="chat-backup", model="groq/openai/gpt-oss-120b"))

    assert gateway_model.chat(client, "chat-backup", [{"role": "user", "content": "x"}])["message"]["content"] == "hi"


def test_the_provider_an_alias_is_read_from_is_its_first_deployment_not_its_last():
    assert gateway_model.primary_provider("chat") == "gemini" and gateway_model.primary_provider("chat-medium") == "gemini"
    assert gateway_model.primary_provider("chat-backup") == "groq" and gateway_model.primary_provider("chat-local") == "ollama_chat"
    assert gateway_model.primary_provider("not-an-alias") is None
