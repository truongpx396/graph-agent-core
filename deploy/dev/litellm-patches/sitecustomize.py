# Auto-imported at interpreter startup (the stdlib `site` imports a module named `sitecustomize`;
# docker-compose.yml puts this directory on PYTHONPATH for the `litellm` container). It runs before litellm's
# CLI, so the stock ghcr.io/berriai/litellm:main-stable image and entrypoint stay unchanged.
#
# Root cause it works around (verified live): `OllamaChatCompletionResponseIterator.chunk_parser()` runs once
# per top-level Ollama NDJSON chunk and builds a FRESH `Delta`, whose `__init__` numbers each tool_call's
# "index" by its position within THAT chunk's list, restarting at 0 every time (litellm/types/utils.py).
#
# When an `ollama_chat` model (qwen2.5:3b here) answers with two tool calls, Ollama streams them as two
# SEPARATE chunks, so the proxy emits two events BOTH carrying `"index":0` (captured from the raw SSE). A
# spec-correct OpenAI client (including langchain_openai's ChatOpenAI) treats chunks sharing an index as
# fragments of ONE call and concatenates them: name `check_vendor_status_pagerun_python_in_sandbox`, arguments
# `{"url": ...}{"script": ...}`. That is unparseable, never a real tool, so the agent fails the call and burns
# a retry believing the tool doesn't exist.
#
# Evidence: Langfuse traces 3c6ed3b0 (2026-09-09) and fc0a31db/dbd2c02b (2026-09-08), the incident `_make_llm`
# first tried to fix with `parallel_tool_calls=False`. That is a no-op here: litellm's ollama_chat doesn't
# list the parameter and `drop_params: true` silently discards it.
#
# The fix belongs where it is wrong: one globally increasing index per response. This pre-stamps each
# tool_call dict's "index" with a counter on the iterator INSTANCE (one per streamed response, so nothing
# leaks across requests) before `Delta.__init__` sees the list; `Delta` only invents an index when none is
# present.
#
# Deliberately defensive: `main-stable` is a floating tag, so the internals patched here may shift on a
# `docker compose pull`. If so, this fails LOUD (a stderr line in `docker logs litellm`) rather than silently
# no-op-ing back into the original bug.
import sys

try:
    import litellm.llms.ollama.chat.transformation as _ollama_chat_transform

    _Iterator = _ollama_chat_transform.OllamaChatCompletionResponseIterator
    _original_chunk_parser = _Iterator.chunk_parser

    def _patched_chunk_parser(self, chunk):
        try:
            tool_calls = (chunk.get("message") or {}).get("tool_calls")
            if tool_calls:
                counter = getattr(self, "_ollama_tool_call_index_counter", 0)
                for tool_call in tool_calls:
                    if isinstance(tool_call, dict) and tool_call.get("index") is None:
                        tool_call["index"] = counter
                        counter += 1
                self._ollama_tool_call_index_counter = counter
        except Exception as exc:  # noqa: BLE001 - never let the patch itself break a real response
            print(
                f"[litellm-patches] ollama_chat index patch raised, "
                f"falling back to stock behavior for this chunk: {exc!r}",
                file=sys.stderr,
            )
        return _original_chunk_parser(self, chunk)

    _Iterator.chunk_parser = _patched_chunk_parser
    print(
        "[litellm-patches] applied ollama_chat multi-tool-call index fix "
        "(see deploy/dev/litellm-patches/sitecustomize.py for why)",
        file=sys.stderr,
    )
except Exception as exc:  # noqa: BLE001 - fail loud to stderr, never crash proxy startup
    print(
        f"[litellm-patches] FAILED to apply ollama_chat tool_call index fix: {exc!r} "
        "-- a turn where the model calls more than one tool at once will silently "
        "corrupt both calls into one unusable tool_call again (see "
        "deploy/dev/litellm-patches/sitecustomize.py and app/agent/graph/utils.py's _make_llm comment)",
        file=sys.stderr,
    )


# Second patch: Gemini 4 models need the same placeholder thought signature as Gemini 3 ones.
#
# Root cause (verified live 2026-11-29 on litellm 1.94.1): Google refuses a replayed function call that carries no `thoughtSignature`, and a
# call made by another model has none. LiteLLM adds the placeholder Google documents for that only when `_is_gemini_3_or_newer(model)` says so,
# and it says so by looking for "gemini-3" in the name. `gemini-4-hydrogen` (dev's `chat-strong`) therefore answered 400 as soon as a turn
# escalated to it after `chat` had called a tool, which the app does not fall back from: the turn failed.
#
# The function also stops penalty parameters being sent and sets thinking levels for these models, which is as right for Gemini 4.
try:
    from litellm.llms.vertex_ai.gemini.vertex_and_google_ai_studio_gemini import (
        VertexGeminiConfig,
    )

    _original_is_gemini_3_or_newer = VertexGeminiConfig._is_gemini_3_or_newer

    def _patched_is_gemini_3_or_newer(model):
        return _original_is_gemini_3_or_newer(model) or "gemini-4" in model

    VertexGeminiConfig._is_gemini_3_or_newer = staticmethod(_patched_is_gemini_3_or_newer)
    print("[litellm-patches] applied Gemini 4 thought-signature fix (see deploy/dev/litellm-patches/sitecustomize.py for why)", file=sys.stderr)
except Exception as exc:  # noqa: BLE001 - fail loud to stderr, never crash proxy startup
    print(
        f"[litellm-patches] FAILED to apply the Gemini 4 thought-signature fix: {exc!r} -- a turn escalated to a Gemini 4 model after "
        "another model called a tool will fail with HTTP 400 (see deploy/dev/litellm-patches/sitecustomize.py)",
        file=sys.stderr,
    )


# Third patch: a quota refusal from Google stays a 429 whatever its text says.
#
# Root cause (verified live 2026-11-30 on litellm 1.94.1): `_map_vertex_exception` (used for `gemini/` too) asks `"403" in error_str` BEFORE it
# looks for a 429, and error_str is Google's whole error body. A daily-quota body ends "Please retry in 19h40m15.340370076s.", which contains
# "403", so the refusal became a 403 BadRequestError. A STREAMED call (every call this app makes) that raises a 4xx other than 429 gets no
# failover at all: no backup key, no `fallbacks`, and the app does not repeat a 403 on `chat` either. The turn
# failed with "something went wrong". The HTTP status says what happened; the text of the body does not.
try:
    import httpx
    import litellm
    from litellm.litellm_core_utils import exception_mapping_utils as _mapping

    _original_map_vertex_exception = _mapping._map_vertex_exception  # looked up by `exception_type` at call time, so replacing it here is enough

    def _patched_map_vertex_exception(**kwargs):
        if getattr(kwargs.get("original_exception"), "status_code", None) == 429:
            raise litellm.RateLimitError(
                message=f"litellm.RateLimitError: {kwargs['custom_llm_provider']}Exception - {kwargs['error_str']}",
                model=kwargs["model"],
                llm_provider=kwargs["custom_llm_provider"],
                litellm_debug_info=kwargs.get("extra_information"),
                response=httpx.Response(status_code=429, request=httpx.Request("POST", "https://generativelanguage.googleapis.com/")),
            )
        return _original_map_vertex_exception(**kwargs)

    _mapping._map_vertex_exception = _patched_map_vertex_exception
    print("[litellm-patches] applied Google 429 mapping fix (see deploy/dev/litellm-patches/sitecustomize.py for why)", file=sys.stderr)
except Exception as exc:  # noqa: BLE001 - fail loud to stderr, never crash proxy startup
    print(
        f"[litellm-patches] FAILED to apply the Google 429 mapping fix: {exc!r} -- a spent quota whose message contains '403' will fail the "
        "turn instead of trying the next key or the fallback (see deploy/dev/litellm-patches/sitecustomize.py)",
        file=sys.stderr,
    )


# Fourth patch: a stream that fails after the client was sent a chunk is not continued on another key. It fails with the error it had.
#
# Root cause (reproduced offline 2026-12-17 on litellm 1.94.1 through the real Router with two stubbed keys; Langfuse traces 1121b3d2, 03ae2510, a2af9b39, 3f9cf73d,
# 5c677059, 1a5285f9): when a STREAMED call fails after its first chunk (a dropped connection, a 503, a 429 part way), `Router.stream_with_fallbacks` repeats it on the next
# key with the messages PLUS a system line and an assistant message `{"prefix": True}` holding the text so far. Gemini has no prefill, so `contents` ends on a `model` turn
# and Google answers 400 "Requests ending with a model turn are not supported". Nothing repeats a 400, so a passing 429 or 503 became a failed turn (10 generations in 6
# of the last 125 traces, and a rewrite the output check asked for was one of them). A failure BEFORE the first chunk repeats the original messages and works: that is the key
# failover this config relies on, and it is left alone.
#
# What the client has already read cannot be taken back, so no repeat on another key can be right (it would append a second answer to the first, or a second tool call to
# half of one). The call fails with the provider's own error instead, a 429 or 503 the app repeats whole (`AGENT_RETRY_POLICY`, app/agent/graph/core.py), as it already does for a 4xx here.
try:
    from litellm.exceptions import MidStreamFallbackError
    from litellm.litellm_core_utils.streaming_handler import CustomStreamWrapper

    _original_handle_stream_fallback_error = CustomStreamWrapper._handle_stream_fallback_error

    def _patched_handle_stream_fallback_error(self, e):
        try:
            _original_handle_stream_fallback_error(self, e)
        except MidStreamFallbackError as midstream:
            if midstream.is_pre_first_chunk or midstream.original_exception is None:
                raise
            raise midstream.original_exception from midstream

    CustomStreamWrapper._handle_stream_fallback_error = _patched_handle_stream_fallback_error
    print("[litellm-patches] applied mid-stream fallback fix (see deploy/dev/litellm-patches/sitecustomize.py for why)", file=sys.stderr)
except Exception as exc:  # noqa: BLE001 - fail loud to stderr, never crash proxy startup
    print(
        f"[litellm-patches] FAILED to apply the mid-stream fallback fix: {exc!r} -- a streamed call that fails after its first chunk will be repeated on "
        "the next key with an assistant message last, which Gemini refuses with HTTP 400 (see deploy/dev/litellm-patches/sitecustomize.py)",
        file=sys.stderr,
    )
