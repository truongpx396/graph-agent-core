"""Message helpers with no dependency on `State` or node logic — a leaf module.

- Telling the person's own messages from the graph's retry artifacts
  (`RETRY_ARTIFACT_KEY`, `is_user_message`), and locating the last/previous user
  message (`last_human_message`, `previous_human_message`).
- Where the current turn starts (`current_turn_messages`).
- Answering a tool batch that will not run (`reject_tool_calls`).
- Keeping a model's tool call ids short enough to be database keys (`with_bounded_tool_call_ids`).
- Building retrieval query text for a follow-up that points back (`retrieval_query`, with the
  crude word-overlap helper `content_words` it and the citation checks share).
- Cutting an answer into sentences the way the citation checks and the closing-offer repair need
  it (`sentence_spans`, `split_sentences`): a `[n]` marker belongs to the sentence it follows.
- Normalizing a `HumanMessage`'s content — plain string or multimodal content list
  (pattern 44) — to its text portion (`human_text`, `human_has_content`).

`human_text`/`human_has_content` are also unit-tested directly by
`tests/agent/graph/test_multimodal.py`.
"""
import hashlib
import re
from typing import Any, TypeGuard

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    ToolCall,
    ToolMessage,
)

from app.core.system_runs import parse_first_message

# What the person is told when a request is refused, by the app's own screening (`reject_moderation`) or
# by the gateway's content guardrail (`agent`). One text, so a refusal reads the same whoever made it
# and says nothing about which rule fired: naming it would only help someone rephrase around it.
CANNOT_HELP_MESSAGE = "I can't help with that request."

# Marks the AIMessage `agent` writes when the gateway's guardrail refused the call (`additional_kwargs`,
# like RETRY_ARTIFACT_KEY below). `graph_edge_route_after_agent` ends the turn on it, through `no_answer`, so the
# refusal is the answer: no retry, no follow-ups, no cache write.
GATEWAY_REFUSAL_KEY = "gateway_refusal"

# Replaces the text of a message the gateway's guardrail refused, in the stored thread. The gateway scans
# the WHOLE message list on every call, so leaving the refused text in the thread refuses every later turn.
WITHHELD_MESSAGE = "[This message was withheld: a content policy refused it.]"

# Tags a message the graph wrote into the thread to drive a retry, so the
# readers below can tell it from conversation. `retry_output` appends its
# corrective feedback as a HumanMessage (the only role a model will treat as
# an instruction to act on), and tags the rejected answer it answers. Both
# stay in the thread through the retry loop, because the retry needs them;
# everything that looks for "the user's message" or "this turn" skips them,
# and the agent node drops earlier turns' ones before it calls the model.
# See GRAPH_PATTERNS.md pattern 5. Never set on an AIMessage with tool_calls:
# dropping that one later would orphan its ToolMessages.
RETRY_ARTIFACT_KEY = "retry_artifact"


# Tags a compaction breadcrumb SystemMessage so
# runtime/stream.py::get_session_messages can pick it out — every OTHER
# SystemMessage stays hidden from transcript replay. A
# SystemMessage specifically: _messages_to_trim already excludes all
# SystemMessages from both token count and removal candidates, so this
# breadcrumb is free and never itself gets trimmed later — unlike
# history_summary (replaced each compaction) or the context/summary
# SystemMessages agent() synthesizes per-call and never persists. The agent
# node passes it to the model. See GRAPH_PATTERNS.md pattern 41.
COMPACTION_MARKER_KEY = "compaction_marker"


# Marks the answer `context_gap` took back (docs/GRAPH_PATTERNS.md pattern 105): a retry artifact like any rejected answer, but also never shown to the
# model again, and what `check_output` puts back when the second look looked nothing up.
CONTEXT_GAP_KEY = "context_gap_original"


# On an answer: the Langfuse trace it was written in, so a person's later rating of it can find that trace (RUNTIME_PATTERNS.md 129). Under the same
# name in `config["configurable"]`, where the runtime puts the turn's. On the message, so it is checkpointed with it and deleted with the conversation.
# The model is never sent it: the OpenAI client forwards a fixed set of `additional_kwargs`.
ANSWER_TRACE_KEY = "answer_trace_id"


def is_compaction_marker(message: BaseMessage) -> bool:
    return bool((getattr(message, "additional_kwargs", None) or {}).get(COMPACTION_MARKER_KEY))


def is_retry_artifact(message: BaseMessage) -> bool:
    return bool((getattr(message, "additional_kwargs", None) or {}).get(RETRY_ARTIFACT_KEY))


def is_user_message(message: BaseMessage) -> TypeGuard[HumanMessage]:
    """A HumanMessage the person sent, not retry feedback the graph wrote."""
    return isinstance(message, HumanMessage) and not is_retry_artifact(message)


def last_human_message(messages: list[BaseMessage]) -> HumanMessage | None:
    return next((m for m in reversed(messages) if is_user_message(m)), None)


def with_turn_notes(question: HumanMessage, before: list[str], after: list[str]) -> HumanMessage:
    """A copy of `question` carrying this call's notes: `before` (reference material: retrieved context, the
    summary of earlier turns) ahead of what the person wrote, `after` (short reminders) behind it. Same id and
    `additional_kwargs`; the copy goes to the model and is never written back, so the stored question stays
    what was typed. Multimodal content (pattern 44) keeps its image parts, with the notes as text parts around
    them.

    Why a user message, not system messages (pattern 79): Ollama's chat template has one system slot at the
    top and the server hoists EVERY system message into it. Context and reminders sent as system messages
    never sat next to the question and, changing every turn, changed the start of the prompt each time, so the
    server's prompt cache matched only the domain prompt and re-read the whole history (Langfuse trace
    `889b5405`: 5,448 of 6,360 tokens, 17 of 18.5 seconds). Now everything before the question is identical
    from call to call.
    """
    lead, tail = "\n\n".join(before), "\n\n".join(after)
    content = question.content
    new_content: str | list[str | dict[str, Any]]
    if isinstance(content, str):
        new_content = "\n\n".join(part for part in (lead, content, tail) if part)
    else:
        new_content = [
            *([{"type": "text", "text": lead}] if lead else []),
            *content,
            *([{"type": "text", "text": tail}] if tail else []),
        ]
    return question.model_copy(update={"content": new_content})


def previous_human_message(messages: list[BaseMessage], before_index: int) -> HumanMessage | None:
    """The HumanMessage immediately before `before_index` — the prior
    turn's question, used by `retrieval_query` to enrich a
    follow-up that points back. `before_index` is retrieve_context's `anchor`, so
    `messages[:before_index]` is everything before THIS turn. None on the
    first turn."""
    return next(
        (m for m in reversed(messages[:before_index]) if is_user_message(m)),
        None,
    )


# A short question that points back ("explain that", "does it apply to them?") is searched with the previous one. Short alone is not enough: a new
# "who is <name>?" has two content words, was glued to an unrelated question about building agents and fetched passages of a book about them instead
# of the page about that person (RETRIEVAL_AND_MODEL_PATTERNS.md 132). 4 sits below genuine questions and at/above short follow-ups.
_SHORT_QUERY_MAX_CONTENT_WORDS = 4
# "he" and "she" count at any length: a question to a knowledge base seldom holds the person they stand for ("is she a good fit for the platform
# team or the data team?"). "it", "they" and "this" count only in a short one, because a longer question usually names what they stand for itself.
_PERSON_PRONOUN_RE = re.compile(r"\b(he|him|his|she|her|hers)\b", re.IGNORECASE)
_BACK_REFERENCE_RE = re.compile(
    r"\b(it|its|they|them|their|theirs|this|that|these|those)\b"
    r"|\b(more|detail|details|detailed|elaborate|expand|continue|again|else|another|same|above|also|too|instead|examples?)\b"
    r"|\b(what|how) about\b|\bwhich one\b"
    r"|^\W*(and|but|or|so|then|in|for|with|without)\b",
    re.IGNORECASE,
)
# A message made only of these has nothing to search for on its own: "why?", "how so?", "yes please".
_NOTHING_OF_ITS_OWN = frozenset("who what when where which why how so and then go on yes no ok okay sure pls please".split())


def points_back(text: str) -> bool:
    """True when the message refers to the conversation ("explain that", "and for March?", "yes please") and so cannot be searched, or cached, alone.
    English words only, and it fails OPEN for another language or an implied subject: retrieval can afford that (a weaker search), a cache cannot rest on it
    alone, which is why `graph/cache.py` also asks for a minimum length and for a grounded answer."""
    if _PERSON_PRONOUN_RE.search(text) or set(re.findall(r"\w+", text.lower())) <= _NOTHING_OF_ITS_OWN:
        return True
    return len(content_words(text)) <= _SHORT_QUERY_MAX_CONTENT_WORDS and bool(_BACK_REFERENCE_RE.search(text))


def retrieval_query(current_text: str, previous_human: HumanMessage | None) -> str:
    """The text `retrieve_context` searches on: the current turn's question, and the PRIOR turn's question before it when the current one points back
    at the conversation and so cannot be searched alone.

    Found live (Langfuse trace `e46c97c4`): "pls be more the detailed" alone matched nothing in Qdrant, so the model answered with generic filler
    while still reusing `[1]`/`[2]` citations from the previous turn.

    Only one turn back, not the whole history: a chain of follow-ups isn't chased, and reaching further risks a stale topic. The words are English: a
    follow-up in another language is searched on its own, as is one that only implies its subject ("the cost?").
    """
    if previous_human is not None and points_back(current_text):
        return f"{human_text(previous_human)} {current_text}"
    return current_text


# A message made only of a greeting, thanks or goodbye has nothing in it to look up. Found live (Langfuse trace `8f8e5688`): "hi" fetched a passage of a book
# that quotes "Hello, who are you?" and five memories with it, none of them about anything, and an earlier "hi" in that thread made the model call
# `search_docs("hi")` (RETRIEVAL_AND_MODEL_PATTERNS.md 136). Deliberately narrow: yes/no/ok are answers to a question the agent asked, and `retrieval_query`
# above still searches them with the previous question.
_COURTESY_ANCHORS = frozenset(
    "hi hello hey hiya howdy yo thanks thank thx ty cheers bye goodbye cya morning afternoon evening night later".split()
)
_COURTESY_FILLER = frozenset("there you so much very a lot again all everyone team good see many guys folks".split())
_COURTESY_MAX_WORDS = 5


def is_courtesy(text: str) -> bool:
    """True when `text` is only a greeting, thanks or goodbye ("hi", "thanks a lot", "good morning team", "see you later").

    Every word must be on the two short lists and at least one must be a greeting word, so "hi, who is Priya?" and "hello world" are searched as before.
    English words only, and a message in another language fails open: it is searched, as it always was."""
    words = re.findall(r"\w+", text.lower())
    return (
        0 < len(words) <= _COURTESY_MAX_WORDS
        and all(w in _COURTESY_ANCHORS or w in _COURTESY_FILLER for w in words)
        and any(w in _COURTESY_ANCHORS for w in words)
    )


def is_system_run_opening(text: str) -> bool:
    """True for a system run's opening message (`app/core/system_runs.py::first_message`): the server's instruction to the agent, not a question.
    Searching documents with it matched its own words ("skill", "approver") and put an unrelated page in the context, and the answer cache took two
    runs' openings, which differ only in their reference, for the same question (pattern 164)."""
    return parse_first_message(text) is not None


def human_text(message: BaseMessage | None) -> str:
    """The TEXT portion of a HumanMessage's content — a plain string, or
    a multimodal content list (`[{"type": "text", ...}, {"type":
    "image_url", ...}]`, pattern 44) built by
    `runtime/stream.py::_build_human_content` when an image is attached.
    Downstream text-only consumers (moderation, cache key, retrieval
    query) read through this. An image-only message yields "", not an
    error — see `human_has_content` for why that's not "no content."
    """
    if message is None:
        return ""
    content = message.content
    if isinstance(content, str):
        return content
    return "".join(
        part.get("text", "")
        for part in content
        if isinstance(part, dict) and part.get("type") == "text"
    )


def human_has_content(message: BaseMessage | None) -> bool:
    """True if this message has SOME real content — non-empty text OR at
    least one image part. A plain `human_text(message).strip()` check
    alone would wrongly reject a genuine image-only question as empty
    input in graph_edge_route_after_validate_input."""
    if message is None:
        return False
    content = message.content
    if isinstance(content, str):
        return bool(content.strip())
    if human_text(message).strip():
        return True
    return any(isinstance(part, dict) and part.get("type") == "image_url" for part in content)


def current_turn_messages(messages: list[BaseMessage]) -> list[BaseMessage]:
    """Messages in the CURRENT turn only — from the most recent message the
    person sent (inclusive; `retry_output`'s feedback is a HumanMessage too but
    not a turn start, see `is_user_message`) onward, never spanning into a
    prior turn.
    Shared by graph/routing.py's `_current_turn_tool_call_batches`
    (pattern 34) and `skipped_required_sandbox_after_skill`, each
    filtering it differently afterward."""
    last_human_index = next(
        (i for i in range(len(messages) - 1, -1, -1) if is_user_message(messages[i])),
        None,
    )
    return messages[last_human_index:] if last_human_index is not None else messages


def context_gap_original(messages: list[BaseMessage]) -> AIMessage | None:
    """The answer this turn took back to look again, or None when it has not (so this is also "is this the second look")."""
    return next((x for x in current_turn_messages(messages) if isinstance(x, AIMessage) and x.additional_kwargs.get(CONTEXT_GAP_KEY)), None)


def tool_ran_this_turn(messages: list[BaseMessage]) -> bool:
    return any(isinstance(x, ToolMessage) for x in current_turn_messages(messages))


def reject_tool_calls(tool_calls: list[ToolCall], reason: str) -> list[ToolMessage]:
    """Every pending tool_call needs a matching ToolMessage, or the next LLM
    call fails OpenAI's tool-response validation — shared by
    human_approval's rejection path and too_many_tool_calls below, which
    both need to abort a batch of tool calls without running them.

    Each rejection carries the tool's `name`, like a real result does:
    `pending_skill_required_tool` counts a required tool as dealt with only when a ToolMessage
    NAMES it, so a call the person rejected (or any batch aborted here) used to leave the tool
    "pending", and the agent kept being told to call what had just been declined.

    Each carries `NOT_RUN` as its artifact (never sent to the model): a playbook's progress counts a step done only when a tool it names RAN, and a
    declined call's message otherwise looks like any result (pattern 166)."""
    return [ToolMessage(content=reason, tool_call_id=tc["id"], name=tc["name"], artifact=NOT_RUN) for tc in tool_calls]


NOT_RUN = "not_run"
# What `human_approval` answers a batch with: the person said no, or a stop cancelled the pause.
REJECTED_BY_REVIEWER = "Rejected by human reviewer."
CANCELLED_BY_REQUEST = "Cancelled by request — this action will not run."


# A tool call's id is the key `idempotent()` claims and the stores keep UNIQUE (constitution Principle IV), and Postgres indexes at most about 2,700
# bytes of it. LiteLLM packs Gemini's thought signature into the id: 4,000 to 6,000 characters on a hard question (GRAPH_PATTERNS.md pattern 111).
MAX_TOOL_CALL_ID_BYTES = 2000


def bounded_tool_call_id(tool_call_id: str) -> str:
    """The id itself if it fits, else a digest of it: the same input always gives the same id, and different inputs give different ones."""
    if len(tool_call_id.encode()) <= MAX_TOOL_CALL_ID_BYTES:
        return tool_call_id
    return f"call_{hashlib.sha256(tool_call_id.encode()).hexdigest()}"


def with_bounded_tool_call_ids(message: Any) -> tuple[Any, int]:
    """`message` with every over-long tool call id replaced wherever it carries it, and how many calls that was. The message itself when none is.
    A streamed reply holds each id in `tool_call_chunks` too, which a reload rebuilds `tool_calls` from."""
    if not isinstance(message, AIMessage):
        return message, 0
    shortened: set[str] = set()

    def bound(calls: list[Any]) -> list[Any]:
        out = []
        for call in calls:
            raw = call.get("id")
            if raw and (new := bounded_tool_call_id(raw)) != raw:
                shortened.add(raw)
                call = {**call, "id": new}
            out.append(call)
        return out

    update: dict[str, Any] = {"tool_calls": bound(message.tool_calls), "invalid_tool_calls": bound(message.invalid_tool_calls)}
    if chunks := getattr(message, "tool_call_chunks", None):
        update["tool_call_chunks"] = bound(chunks)
    if raw_calls := message.additional_kwargs.get("tool_calls"):
        update["additional_kwargs"] = {**message.additional_kwargs, "tool_calls": bound(raw_calls)}
    return (message.model_copy(update=update), len(shortened)) if shortened else (message, 0)


# What a model is told about a call with no result on record. Not "it did not run": a crash between a tool's side effect and the checkpoint
# leaves the same history, and a model told it never ran would repeat it under a new call id (constitution Principle IV).
UNRECORDED_CALL_MESSAGE = "[No result was recorded for this call. It may or may not have run: check before repeating it.]"


def with_unanswered_calls_closed(messages: list[BaseMessage]) -> list[BaseMessage]:
    """`messages` with a result after every tool call that has none, for the COPY sent to the model: an OpenAI-style API rejects the whole
    history otherwise, so one lost call would leave the conversation unusable. An approval paused under LangGraph 0.2 is such a call: 0.6
    cannot resume it (GRAPH_PATTERNS.md pattern 16). Nothing is run and the saved thread is not changed."""
    answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
    closed: list[BaseMessage] = []
    for message in messages:
        closed.append(message)
        if isinstance(message, AIMessage):
            lost = [tc for tc in message.tool_calls if tc["id"] not in answered]
            closed.extend(reject_tool_calls(lost, UNRECORDED_CALL_MESSAGE))
    return closed


# A small, deliberately crude stopword list — good enough to stop common
# words from inflating an overlap ratio, without pulling in an NLP
# dependency for what's fundamentally a coarse, directional heuristic.
_STOPWORDS = frozenset(
    "a an the is are was were and or of to in for on at by with from that "
    "this it its be as you your can will if not into their his her they "
    "he she we".split()
)
_WORD_RE = re.compile(r"[a-z0-9]+")


def content_words(text: str) -> set[str]:
    return {
        w for w in _WORD_RE.findall(text.lower()) if w not in _STOPWORDS and len(w) > 2
    }


# A sentence ends at ./!/? followed by whitespace or the end of the text. A bracket marker written
# AFTER the full stop on the same line ("... are free. [1]") is part of that sentence, not the start of
# the next one: models write it both ways, and Langfuse trace `1e46b2c8` showed what binding it
# forward costs: `[1]` was judged against the NEXT sentence ("[1] Would you like more
# information...?"), which shares nothing with the source, so a correct citation was reported as
# misattributed. Horizontal whitespace only: a marker that starts a new line is ambiguous, and a
# leading marker is how a model lists a source, so it stays with the sentence that follows it and a
# marker put on the wrong sentence is still seen there.
_SENTENCE_RE = re.compile(r"\S.*?(?:[.!?](?:[ \t]*\[\d+\])*(?=\s|\Z)|\Z)", re.DOTALL)


def sentence_spans(text: str) -> list[tuple[int, int]]:
    """`(start, end)` of each sentence in `text`: no leading whitespace, a trailing marker included.

    Coarse on purpose, the same posture as `content_words` (no NLP dependency). An abbreviation
    ("e.g. this") splits as it always did; a decimal point ("3.14") does not, since a boundary needs
    whitespace after the full stop."""
    if not isinstance(text, str):
        return []
    return [(m.start(), m.end()) for m in _SENTENCE_RE.finditer(text)]


def split_sentences(text: str) -> list[str]:
    """The sentences of `text`, each an exact substring of it and in order (callers locate them
    again with `text.find`)."""
    return [text[start:end] for start, end in sentence_spans(text)]


# What an earlier turn's long tool result is replaced by in what the model is SENT (never in what is stored). The tool_call_id and the name stay on the
# message, so every tool call still has its answer, which an OpenAI-style API insists on (pattern 8).
STALE_TOOL_RESULT_NOTE = "[Earlier result of {name}, omitted to save space. Call the tool again if you need it.]"


def without_stale_tool_results(messages: list[BaseMessage], max_chars: int) -> list[BaseMessage]:
    """A copy of `messages` in which each ToolMessage from a turn BEFORE the current one that is longer than `max_chars` is replaced by a short note.

    A crawled page (up to 20,000 characters), a sandbox output, a loaded skill's full text and a subagent's answer were each paid for again on every later
    call, every round of every later turn, until history passed `HISTORY_TOKEN_CEILING` and `compact_history` summarised it, and on a small model a long
    stale result also pushes the current question away from where it generates (pattern 79). The stored `state["messages"]` and the checkpoint keep the
    full results; this only shortens the copy the model reads. Items are replaced in place, so no index (the retrieval anchor) moves. 0 turns it off.

    Cost: the provider's prompt cache keeps the previous call's prefix, so when a new turn starts the previous turn's long results become notes and the
    prefix changes once, at that point; within a turn it is stable. One cache miss per turn buys a much shorter prompt on every call
    (PRODUCTION_REVIEW.md R31)."""
    turn_start = next((i for i in range(len(messages) - 1, -1, -1) if is_user_message(messages[i])), None)
    if not max_chars or turn_start is None:
        return messages
    out = list(messages)
    for i in range(turn_start):
        m = out[i]
        if isinstance(m, ToolMessage) and len(str(m.content)) > max_chars:  # the content may be a list of parts
            out[i] = m.model_copy(update={"content": STALE_TOOL_RESULT_NOTE.format(name=m.name or "a tool")})
    return out
