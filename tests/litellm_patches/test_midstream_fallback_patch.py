"""Regression test for the fourth patch in deploy/dev/litellm-patches/sitecustomize.py: a streamed call that fails AFTER the client was sent a chunk must fail with its own error,
not be repeated on the next key with an assistant message last.

Live evidence: Langfuse traces 1121b3d2, 03ae2510, a2af9b39, 3f9cf73d, 5c677059 and 1a5285f9 (2026-12-16), ten model calls that Google answered 400 "Requests ending with a model turn
are not supported" for a request that was well formed. The first test documents the cause against the STOCK litellm this project's gateway image provides (1.94.1, a floating tag):
`Router.stream_with_fallbacks` repeats a stream that died after text with the messages plus an assistant `prefix` message, and Gemini turns that into a `contents` list that ends on
`model`. The second proves the patch fails the call instead; the third that a failure BEFORE the first chunk still moves to the next key, which is the failover the dev config is built on.

The HTTP layer is stubbed: nothing leaves the process.
"""
import importlib.util
import json
from pathlib import Path

import pytest

httpx = pytest.importorskip("httpx", reason="needs the litellm package this project's gateway runs")
litellm = pytest.importorskip("litellm", reason="needs the litellm package this project's gateway runs")
http_handler = pytest.importorskip("litellm.llms.custom_httpx.http_handler")
streaming = pytest.importorskip("litellm.litellm_core_utils.streaming_handler")
mapping = pytest.importorskip("litellm.litellm_core_utils.exception_mapping_utils")
gemini = pytest.importorskip("litellm.llms.vertex_ai.gemini.vertex_and_google_ai_studio_gemini")
ollama = pytest.importorskip("litellm.llms.ollama.chat.transformation")
if not hasattr(streaming.CustomStreamWrapper, "_handle_stream_fallback_error"):
    # The app's own dependencies carry an older litellm (1.81.13, no such method): the hook this patch wraps is the gateway image's, 1.94.1.
    pytest.skip("this litellm has no CustomStreamWrapper._handle_stream_fallback_error: the gateway image's 1.94.1 does", allow_module_level=True)

PATCH_PATH = Path(__file__).resolve().parents[2] / "deploy" / "dev" / "litellm-patches" / "sitecustomize.py"
# Taken at import, before any test has loaded the patch file, which holds every patch and replaces all of these.
_STOCK_HANDLER = streaming.CustomStreamWrapper.__dict__["_handle_stream_fallback_error"]
_STOCK_MAP_VERTEX = mapping._map_vertex_exception
_STOCK_GEMINI_3 = gemini.VertexGeminiConfig.__dict__["_is_gemini_3_or_newer"]
_STOCK_CHUNK_PARSER = ollama.OllamaChatCompletionResponseIterator.chunk_parser
_STOCK_POST = http_handler.AsyncHTTPHandler.post

ANSWER_SO_FAR = "The answer so far"
MESSAGES = [{"role": "system", "content": "You are an assistant."}, {"role": "user", "content": "Did we enter any bill twice?"}]


def _sse(text: str, *, finish: bool = False) -> bytes:
    candidate: dict = {"content": {"role": "model", "parts": [{"text": text}]}}
    if finish:
        candidate["finishReason"] = "STOP"
    return ("data: " + json.dumps({"candidates": [candidate], "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 3, "totalTokenCount": 8}}) + "\n\n").encode()


class _DropsMidStream(httpx.AsyncByteStream):
    """A Google stream that sends `text` (if any) and then loses the connection."""

    def __init__(self, text: str | None):
        self.text = text

    async def __aiter__(self):
        if self.text:
            yield _sse(self.text)
        raise httpx.RemoteProtocolError("peer closed connection without sending complete message body")


class _Finishes(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield _sse(" is fine.", finish=True)


@pytest.fixture(autouse=True)
def _stock_litellm():
    yield
    streaming.CustomStreamWrapper._handle_stream_fallback_error = _STOCK_HANDLER
    mapping._map_vertex_exception = _STOCK_MAP_VERTEX
    gemini.VertexGeminiConfig._is_gemini_3_or_newer = _STOCK_GEMINI_3
    ollama.OllamaChatCompletionResponseIterator.chunk_parser = _STOCK_CHUNK_PARSER
    http_handler.AsyncHTTPHandler.post = _STOCK_POST


def _load_patch_module():
    spec = importlib.util.spec_from_file_location("_midstream_fallback_patch", PATCH_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)


def _two_keys(first_key_stream: httpx.AsyncByteStream) -> dict[str, dict]:
    """Stub Google: key `k1` answers with `first_key_stream`, key `k2` finishes. Returns what each key was SENT, by key."""
    sent: dict[str, dict] = {}

    async def post(self, url, data=None, headers=None, stream=False, **kwargs):
        key = (headers or {}).get("x-goog-api-key") or url.split("key=")[-1]
        sent[key] = json.loads(data)
        request = httpx.Request("POST", url)
        body = first_key_stream if key.endswith("k1") else _Finishes()
        return httpx.Response(200, request=request, stream=body, headers={"content-type": "text/event-stream"})

    http_handler.AsyncHTTPHandler.post = post
    return sent


async def _stream_through_router() -> str:
    router = litellm.Router(
        model_list=[
            {"model_name": "chat", "litellm_params": {"model": "gemini/gemini-3.5-flash-lite", "api_key": key, "order": order, "num_retries": 0}}
            for order, key in enumerate(("k1", "k2"), start=1)
        ],
        num_retries=0,
    )
    text = ""
    response = await router.acompletion(model="chat", messages=MESSAGES, stream=True)
    async for chunk in response:
        text += (chunk.choices[0].delta.content or "") if chunk.choices else ""
    return text


def _roles(body: dict) -> list[str]:
    return [turn["role"] for turn in body["contents"]]


async def test_stock_litellm_repeats_a_stream_that_died_after_text_with_a_model_turn_last():
    sent = _two_keys(_DropsMidStream(ANSWER_SO_FAR))

    await _stream_through_router()

    assert _roles(sent["k1"]) == ["user"]
    assert _roles(sent["k2"])[-1] == "model", "the repeat ends on the text so far: Gemini answers 400 to that"


async def test_the_patch_fails_a_stream_that_died_after_text_instead_of_repeating_it():
    _load_patch_module()
    sent = _two_keys(_DropsMidStream(ANSWER_SO_FAR))

    with pytest.raises(litellm.APIConnectionError):
        await _stream_through_router()

    assert "k2" not in sent, "the client already read the first key's text: another key must not be asked to continue it"


async def test_the_patch_still_moves_a_call_that_failed_before_its_first_chunk_to_the_next_key():
    _load_patch_module()
    sent = _two_keys(_DropsMidStream(None))

    text = await _stream_through_router()

    assert text == " is fine."
    assert _roles(sent["k2"]) == ["user"], "repeated with the original messages, nothing appended"
