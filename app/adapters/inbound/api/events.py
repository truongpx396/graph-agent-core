"""The server-sent events the streaming routes send, as models for the OpenAPI document and for nothing else.

A stream is a sequence of `data: <one JSON object>` frames, and each object's `type` says which. A chat stream's frames also carry an `id:` (the position a client
sends back as `Last-Event-ID` to read on after a dropped connection) and the stream sends the SSE comment `: keepalive` while it is silent; an ingest stream's frames
have neither. No stream has an `event:` field. Standard SSE parsers ignore comments and fields they do not use. OpenAPI 3.1 has no way to say "a stream of these", so the document puts the schema of ONE event under `text/event-stream`, which is
what 3.2's `itemSchema` says properly; the route's description says so too.

A client ignores a `type` it does not know. A strict validator cannot, so a new member of the union is a major version (`make openapi-breaking`):
specs/025 declares what its phases need at once. For the same reason a vocabulary that may grow is a string with `x-extensible-enum`, not an enum.

Nothing builds an event through these models: events are plain dicts made in a hot loop (a `token` per token) in
app/agent/runtime/stream.py and the workers. What keeps a model from lying is the tests, which hold the events the real stream code and the
workers' own publishing make to the committed document (tests/agent/conftest.py, tests/adapters/inbound/workers/conftest.py).
"""
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field


class EventStreamResponse(StreamingResponse):
    """For `response_class=` only, so the document lists a route's body as `text/event-stream`. FastAPI documents the body under the response
    class's media type, and StreamingResponse has none (it would say `application/json`)."""

    media_type = "text/event-stream"


# --- a chat turn: POST /chat/stream/queued, /chat/resume and /chat/cancel ---------------------------------------------------------


class Citation(BaseModel):
    marker: str = Field(description="`[1]`, `[2]`... as the answer cites it.")
    doc_id: str
    title: str
    text: str
    score: float
    page_id: str | None = Field(default=None, description="Set when the source is a knowledge page: `GET /v1/knowledge/pages/{page_id}` shows each line's original document.")
    source_url: str | None = Field(default=None, description="Where to read the original document (http or https). Absent when it has none, as an uploaded file does.")


class ToolCall(BaseModel):
    name: str
    args: dict[str, Any]


class StatusEvent(BaseModel):
    """Not terminal. Where a turn's job is: `queued` the moment it is accepted, `started` when a worker takes it, before anything runs. A turn and a
    resume have both, `started` again if a crashed worker's job is run again; a cancel has neither. A turn without `started` is waiting for a worker."""

    type: Literal["status"]
    state: str = Field(description="`queued` or `started`. Ignore a value you do not know.", json_schema_extra={"x-extensible-enum": ["queued", "started"]})
    at: datetime
    worker: str | None = Field(default=None, description="On `started`: an opaque label of the worker that took the job.")


class UsageEvent(BaseModel):
    """Just before `done`: what this turn's model calls used, over any approval pause, subagents' included. Null means unknown, never zero."""

    type: Literal["usage"]
    model: str | None = Field(description="The model that wrote the answer. Null when no model did (a cached answer, a refused message).")
    route: str | None = Field(description="The tier that served it. Ignore a value you do not know.", json_schema_extra={"x-extensible-enum": ["local", "medium", "strong"]})
    input_tokens: int | None = Field(description="Of every call. Null when any call's tokens are unknown.")
    output_tokens: int | None
    cached_input_tokens: int | None = Field(
        description="Of `input_tokens`, the part the provider served from its prompt cache (billed at a lower rate). Null when any call's usage is unknown."
    )
    cost_usd: float | None = Field(description="Of every call. Null when any call has no known price or reported no usage.")
    model_calls: int = Field(description="Calls counted. A delegated run that failed is not counted, and makes the other totals null.")


class SystemNoteEvent(BaseModel):
    """Not terminal. Something about the conversation rather than this answer: for example, an earlier approval pause that an app update made unresumable."""

    type: Literal["system_note"]
    content: str


class TokenEvent(BaseModel):
    """A piece of the answer. A `retry` event discards every token before it."""

    type: Literal["token"]
    content: str


# How much a call can do, as its domain declares it. Anything not read_only is approved by a person first (constitution Principle II).
Tier = Literal["read_only", "mutating", "outward"]


class ToolStartEvent(BaseModel):
    """A tool call is starting. `label` and `tier` are the server's: a client shows them and derives nothing from `tool` or `args`."""

    type: Literal["tool_start"]
    tool: str
    args: dict[str, Any]
    subagent: str | None = Field(default=None, description="Set when the call happened inside a subagent's nested run.")
    parent_call_id: str | None = Field(
        default=None,
        description="With `subagent`: the `call_id` of the call that handed it the work. Show this step under that one; the name cannot tell two runs of one subagent apart.",
    )
    call_id: str | None = Field(default=None, description="Pairs this with its `tool_end`, also between parallel calls of one tool.")
    label: str | None = Field(default=None, description='What the tool does, for a person: "Create a support ticket".')
    tier: Tier | None = None
    at: datetime | None = None
    subject: str | None = Field(
        default=None, description="What this call is about, in a few words: a search, a name, a filter. Scrubbed and cut short; absent when there is nothing to add."
    )
    auto_approved: bool | None = Field(default=None, description="True on a write nobody was asked about (autonomous mode). Say so on the step; absent otherwise.")


class ConnectPromptEvent(BaseModel):
    """What the person must connect before a call can run. Offer to connect `app`; once done, the person asks again."""

    kind: str = Field(json_schema_extra={"x-extensible-enum": ["not_connected", "needs_reconnect"]})
    app: str
    app_name: str
    message: str


class ToolEndEvent(BaseModel):
    type: Literal["tool_end"]
    tool: str
    subagent: str | None = None
    parent_call_id: str | None = Field(default=None, description="As on `tool_start`: pair an end by this and `call_id` together.")
    call_id: str | None = None
    outcome: str | None = Field(
        default=None,
        description="`ok`, `error` (it failed) or `refused` (it said no). A turn that recovers from either still ends normally.",
        json_schema_extra={"x-extensible-enum": ["ok", "error", "refused"]},
    )
    kind: str | None = Field(default=None, description="On `refused`: `blocked`, as an error's `details.kind`.")
    duration_ms: int | None = None
    summary: str | None = Field(default=None, description='One line about the result ("6 results"), when the tool has one to give. On `error`: why it failed, when that is known.')
    connect: ConnectPromptEvent | None = Field(
        default=None, description="On a `refused` connected-app call: the app the person must connect (or reconnect) first. Show a connect card (specs/038)."
    )


class ApprovalField(BaseModel):
    """One labelled part of what a call carries (a message, a reason), for a card to lay out under its label."""

    label: str
    value: str = Field(description="Scrubbed and bounded; its line breaks are the writer's, so show them.")


class ApprovalItem(BaseModel):
    """What one pending call would do, in words."""

    call_id: str
    tier: Tier
    title: str
    effect: str = Field(description="The whole effect in one line: for a client that shows no `fields`, and for a channel without a card.")
    fields: list[ApprovalField] = Field(
        default_factory=list,
        description="The same effect as labelled rows, for a tool that carries free text (a message, a description). Empty for the rest: show `effect` then. A client that shows `fields` need not show `effect`.",
    )
    target: str | None = None
    visible_to: str | None = None
    reversible: bool = Field(description="False unless the call changes nothing or can be taken back.")


class ApprovableBy(BaseModel):
    """Whose answer a pause needs, when a call would act through somebody's personal account (specs/038): that person's, whatever roles anyone else holds."""

    accounts: list[str] = Field(description="The accounts the calls would act through, as their owner's provider names them (an email address).")
    you: bool = Field(description="Whether that person is the caller. False: show the pause without a way to approve or reject it (either is a 403).")


class RetryEvent(BaseModel):
    """Not terminal. Discard everything streamed so far: the answer was rejected or replaced, or the model's stream broke and was started again, and fresh tokens (or a corrected one) follow."""

    type: Literal["retry"]


class CompactedEvent(BaseModel):
    """Not terminal. Informational: older context was trimmed before the model ran."""

    type: Literal["compacted"]


class CitationsEvent(BaseModel):
    """Just before `done`, when the answer cited a source."""

    type: Literal["citations"]
    items: list[Citation]
    ungrounded_claims_count: int


class FollowupsEvent(BaseModel):
    """Just before `done`, when the agent has suggestions."""

    type: Literal["followups"]
    items: list[str]


class ApprovalRequiredEvent(BaseModel):
    """Terminal for this request: the turn is paused until `POST /chat/resume` approves or rejects the calls, all of them together."""

    type: Literal["approval_required"]
    tool_calls: list[ToolCall]
    approval_id: str | None = Field(default=None, description="The identity of this pause. Send it with the answer.")
    items: list[ApprovalItem] = Field(default_factory=list, description="One per tool call, in the same order.")
    approvable_by: ApprovableBy | None = Field(default=None, description="Set when only one person may answer; absent when anyone who may answer the conversation's approvals may.")


class DoneEvent(BaseModel):
    """Terminal: the turn finished."""

    type: Literal["done"]
    message_id: str | None = Field(default=None, description="The answer's id, when the turn ended in one: what `POST /chat/feedback` names it by.")


class ErrorEvent(BaseModel):
    """Terminal. `code`, `message` and `details` are the canonical error envelope (app/core/errors.py): switch on `code`, or on `details.kind`
    (`blocked`: a rule said no; `failed`: something went wrong; `lost`: what was waited for or answered is gone; a cancel has none). Every error the API and the
    workers send carries it (a queued job nobody took is `worker_unreachable`, a resume with nothing to resume is `checkpoint_lost` or
    `checkpoint_incompatible`); the fields stay optional in the schema so a client written before that still validates."""

    type: Literal["error"]
    content: str = Field(description="A message for a person; also what a client without the envelope shows.")
    code: str | None = None
    message: str | None = None
    details: dict[str, Any] | None = None


ChatEvent = Annotated[
    StatusEvent
    | TokenEvent
    | ToolStartEvent
    | ToolEndEvent
    | RetryEvent
    | CompactedEvent
    | CitationsEvent
    | FollowupsEvent
    | SystemNoteEvent
    | UsageEvent
    | ApprovalRequiredEvent
    | DoneEvent
    | ErrorEvent,
    Field(discriminator="type"),
]


# --- an upload's progress: GET /ingest/stream/{job_id} -----------------------------------------------------------------------------


class IngestStartedEvent(BaseModel):
    type: Literal["started"]


class IngestProgressEvent(BaseModel):
    type: Literal["progress"]
    done: int
    total: int


class IngestDoneEvent(BaseModel):
    """Terminal."""

    type: Literal["done"]
    chunks: int


class IngestErrorEvent(BaseModel):
    """Terminal. Only a message: an upload's error is not the chat turn's envelope."""

    type: Literal["error"]
    content: str


IngestEvent = Annotated[IngestStartedEvent | IngestProgressEvent | IngestDoneEvent | IngestErrorEvent, Field(discriminator="type")]


# --- what happened in a conversation the caller may read: GET /chat/events ------------------------------------------------------------


class HintsHelloEvent(BaseModel):
    """The first frame, sent once the stream is listening: hints from here on are not missed. A client refetches what it shows when it sees this one (the
    gap before the connection opened, or since the last one dropped, is unknown)."""

    type: Literal["hello"]
    max_age_seconds: int = Field(description="The server ends the stream after this long, with `bye`. Reconnect after a wait with jitter.")
    keepalive_seconds: int = Field(description="A silent stream sends the SSE comment `: keepalive` this often.")


class HintEvent(BaseModel):
    """A signal, never state: something happened in a conversation the caller may read. Ask the API what changed, as yourself (`GET /chat/sessions/{thread_id}/live`
    after `started`, the lists after `settled`). Delivery is at most once: a hint can be lost, and a page keeps a slow safety poll for that."""

    type: Literal["hint"]
    kind: str = Field(
        description="`started`: a worker began a turn, resume or summary in the conversation, and its events can be read. `settled`: it ended or paused. `resync`: hints may "
        "have been lost (this reader fell behind, or the server's connection to its broker dropped): refetch everything shown. Ignore a value you do not know.",
        json_schema_extra={"x-extensible-enum": ["started", "settled", "resync"]},
    )
    thread_id: str = Field(description="Empty for `resync`.")
    domain: str = Field(description="Empty for `resync`.")


class HintsByeEvent(BaseModel):
    """Terminal. The server is ending the stream: `age` (it reached `max_age_seconds`, which is also when the person's roles are read again), `drain` (the API is
    stopping) or `unavailable` (it could not listen: its broker is down, and no `hello` was sent). Reconnect; after `unavailable` wait longer each time."""

    type: Literal["bye"]
    reason: str = Field(
        description="`age`, `drain` or `unavailable`. Ignore a value you do not know.", json_schema_extra={"x-extensible-enum": ["age", "drain", "unavailable"]}
    )


HintStreamEvent = Annotated[HintsHelloEvent | HintEvent | HintsByeEvent, Field(discriminator="type")]
