"""Pydantic request/response models for the FastAPI service."""
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.adapters.inbound.api.events import ApprovableBy, ApprovalItem, Tier, UsageEvent
from app.core.config import (
    CHAT_IMAGE_MAX_CHARS,
    CHAT_MAX_IMAGES,
    CHAT_MESSAGE_MAX_CHARS,
)
from app.core.errors import ErrorCode
from app.core.scrubbing import without_bot_tokens
from app.core.system_runs import LABELS, PLAYBOOK_PATTERN, REF_PATTERN, Label

# A conversation id becomes part of several Redis keys and a checkpoint's primary key. No character pattern: a Telegram conversation id embeds a principal
# (`telegram:<principal>:<chat>`), so only the length is bounded (PRODUCTION_REVIEW.md R14).
THREAD_ID_MAX_LENGTH = 200


class ChatRequest(BaseModel):
    # Here, before the turn is queued: past this point the text is in Redis, a checkpoint, a trace and the model's context (specs/038).
    message: Annotated[str, AfterValidator(without_bot_tokens)] = Field(
        ..., min_length=1, max_length=CHAT_MESSAGE_MAX_CHARS, description="The user's message to the agent."
    )
    thread_id: str = Field(
        default_factory=lambda: str(uuid.uuid4()),
        min_length=1,
        max_length=THREAD_ID_MAX_LENGTH,
        description="Conversation id; reuse it across calls to keep memory.",
    )
    images: list[Annotated[str, StringConstraints(max_length=CHAT_IMAGE_MAX_CHARS)]] = Field(
        default_factory=list,
        max_length=CHAT_MAX_IMAGES,
        description=(
            "Optional image URLs or data URIs to attach to this turn "
            "(GRAPH_PATTERNS.md pattern 44) — passed straight through to "
            "whichever model is configured behind CHAT_MODEL; a "
            "non-vision-capable model simply can't act on them. Never "
            "fetched or decoded by this app itself."
        ),
    )
    # The four below only ever make a turn STRICTER or safer to repeat: none can approve a call, skip the gate or widen what a person may
    # do (constitution Principle II), so a caller may set them freely. A channel that cannot show an approval sets `unattended`.
    require_approval: bool = Field(
        default=False,
        description="Ask for an approval before EVERY tool call, read-only ones included (`make chat-hitl`). Can only add approvals.",
    )
    read_only: bool = Field(
        default=False,
        description=(
            "Offer the model only the tools that read (tier `read_only`) for this turn, its approval pauses included. Nothing that changes data or "
            "reaches outside is bound, and a call to one is rejected. Can only remove tools."
        ),
    )
    unattended: bool = Field(
        default=False,
        description=(
            "Nobody can answer an approval (the Telegram channel): the worker declines a pause and never approves it, "
            "and the conversation is left ready for the next message (GRAPH_PATTERNS.md 89)."
        ),
    )
    # The one flag that makes a turn LESS strict (constitution Principle II, autonomous mode). It is a request, not a grant: the operator, the
    # domain and the gate each have to agree, and anything they do not recognise asks a person.
    autonomous: bool = Field(
        default=False,
        description=(
            "A person asks for this turn to run its listed writes without asking (`GET /v1/runtime`, `auto_approve`). Outward calls still ask, as does "
            "everything after one in the conversation. Ignored with `require_approval`, `read_only` or `unattended`, for a platform's user, and where the "
            "operator has not turned the mode on."
        ),
    )
    replay_key: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        description=(
            "Makes this request one attempt however often it is sent: a second request for the same conversation with the same key "
            "streams the FIRST attempt's turn and starts none, for five minutes from the first one, unless that attempt was withdrawn "
            "(`worker_unreachable`). Scoped to the conversation, and so to its owner."
        ),
    )


class ResumeRequest(BaseModel):
    thread_id: str = Field(..., min_length=1, max_length=THREAD_ID_MAX_LENGTH, description="The paused conversation's thread id.")
    approved: bool = Field(
        ..., description="Approve (true) or reject (false) the pending tool call(s)."
    )
    approval_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=80,
        description=(
            "Which pause this answers: `approval_id` of the `approval_required` event or of the pending approval. If a different pause is waiting, "
            "nothing runs (`approval_superseded`). Omitted, it answers whatever is pending when a worker takes it."
        ),
    )


class CompactRequest(BaseModel):
    thread_id: str = Field(
        ..., min_length=1, max_length=THREAD_ID_MAX_LENGTH, description="The conversation whose earlier turns to summarize. It must be the caller's."
    )


class CancelRequest(BaseModel):
    thread_id: str = Field(
        ...,
        min_length=1,
        max_length=THREAD_ID_MAX_LENGTH,
        description=(
            "The conversation's thread id to cancel — whether it's actively "
            "streaming right now or paused at human_approval; POST /chat/cancel "
            "handles both cases from this one field."
        ),
    )


class IngestUploadResult(BaseModel):
    filename: str = Field(..., description="The uploaded file's original name.")
    job_id: str | None = Field(
        None, description="Poll/stream this at GET /ingest/stream/{job_id}. None if this file failed."
    )
    error: str | None = Field(
        None,
        description=(
            "Set instead of job_id if THIS file failed (bad type, upload, or "
            "publish failure) — other files in the same request still succeed "
            "independently; see ingest_upload's own docstring."
        ),
    )


class FeedbackRequest(BaseModel):
    thread_id: str = Field(..., min_length=1, max_length=THREAD_ID_MAX_LENGTH, description="The conversation the answer is in. It must be the caller's own.")
    rating: Literal["up", "down"] = Field(..., description="Thumbs up or thumbs down.")
    comment: str | None = Field(
        None,
        max_length=1000,
        description="Optional words about the answer. Stored for a reviewer to read, and sent with the rating to the answer's trace, secrets removed. Never shown to the agent.",
    )
    message_id: str | None = Field(
        None,
        min_length=1,
        max_length=128,
        description="The answer's `message_id`, from the `done` event or `GET /chat/sessions/{thread_id}/messages`. Give this where it is known: it does not "
        "change when older messages are compacted away.",
    )
    message_index: int | None = Field(
        None, ge=0, description="The answer's place in the transcript (`index` in `GET /chat/sessions/{thread_id}/messages`). Used when `message_id` is not given."
    )
    request_id: str | None = Field(
        None, min_length=1, max_length=64, description="The `X-Request-Id` of the response that carried the answer. Used when neither of the others is given."
    )

    @model_validator(mode="after")
    def _the_answer_is_identified(self) -> "FeedbackRequest":
        if not self.message_id and self.message_index is None and not self.request_id:
            raise ValueError("give message_id, message_index or request_id: the answer being rated has to be identified")
        return self


# --- Connected apps (specs/038 contracts/http-api.md) ---------------------------------------------------------------------------------

AppTier = Literal["read_only", "mutating", "outward"]
AppScope = Literal["personal", "team"]


class AppCategory(BaseModel):
    id: str = Field(..., description="The category's id, for `GET /v1/apps?category=`.")
    name: str = Field(..., description="The category's name as the page shows it.")
    count: int = Field(..., description="How many apps in it match the search and the tab.")


class AppSummary(BaseModel):
    id: str = Field(..., description="The app's id (`gmail`, `notion`, ...).")
    name: str
    category: str = Field(..., description="Its category's id.")
    logo_url: str = Field(..., description="Its logo, an SVG anyone may fetch.")
    tool_count: int = Field(..., description="How many tools it gives the agent.")
    configured: bool = Field(..., description="False while the deployment has not finished setting it up (its OAuth client, the sealing keys): shown, not connectable.")
    active_connections: int = Field(..., description="Accounts this caller can use with it (their own and the team's) that need no reconnect.")
    scopes_allowed: list[AppScope] = Field(..., description="Who an account of it may be connected for.")


class AppCounts(BaseModel):
    all: int
    connected: int = Field(..., description="Apps with an account of the caller's or the team's.")
    shared: int = Field(..., description="Apps with an account of the team's.")


class AppsResponse(BaseModel):
    counts: AppCounts = Field(..., description="Each tab's count, after the search and the category.")
    categories: list[AppCategory] = Field(..., description="The categories with an app in the search and the tab.")
    apps: list[AppSummary] = Field(..., description="The apps in the search, the tab and the category, in catalog order.")


class AppToolArgument(BaseModel):
    name: str
    type: str = Field(..., description="`string`, `integer`, `boolean`, `email`, `array<...>` or `one of: a | b`.")
    required: bool
    description: str


class AppTool(BaseModel):
    tool_id: str = Field(..., description="The tool's id, `GMAIL_SEND_EMAIL`; the agent calls it by this name in lower case.")
    title: str
    description: str = Field(..., description="What it does, as the agent is told it.")
    tier: AppTier = Field(..., description="`read_only` reads; `mutating` changes something of the account's; `outward` sends something to someone.")
    asks_first: bool = Field(..., description="True for every change and send: the agent waits for a person's approval before it runs.")
    arguments: list[AppToolArgument]


class AppAccount(BaseModel):
    id: str = Field(..., description="The connection's id.")
    name: str = Field(..., description="The person's name for it, else the provider's (an email, a workspace, a bot).")
    account: str = Field(..., description="The provider's own name for it (an email, a workspace, a bot), whatever it was renamed to.")
    label: str | None = Field(..., description="The person's name for it, when they gave one.")
    status: Literal["active", "needs_reconnect"]
    in_use: bool = Field(..., description="The account the agent uses for this app (one per person, one for the team).")
    connected_at: datetime
    last_used_at: datetime | None
    missing_scopes: list[str] = Field(..., description="What the app asks for that the provider did not grant: the tools that need it are refused.")
    blocked_tools: list[str] = Field(..., description="The titles of those tools, for a person to read. A reconnect that allows everything clears it.")


class AppAccounts(BaseModel):
    yours: list[AppAccount] = Field(..., description="The caller's own accounts.")
    team: list[AppAccount] = Field(..., description="The team's accounts, which anyone without their own uses.")


class AppConnectRequest(BaseModel):
    scope: AppScope = Field(..., description="`personal`: only you can use it. `team`: teammates without their own use it (needs `can_manage_team`).")
    return_to: str = Field("/#/apps", max_length=500, description="Where the browser comes back after the provider's sign-in: a path on this site.")
    secret: str | None = Field(None, max_length=512, description="A `secret` app's token (a Telegram bot token). Omit for an `oauth2` app.")


class AppConnectStarted(BaseModel):
    authorize_url: str = Field(..., description="The provider's sign-in page. Send the browser there; it comes back to `return_to`.")


class AppChoice(BaseModel):
    id: str = Field(..., description="What to send back to pick it.")
    name: str = Field(..., description="The provider's name for it (a Facebook Page).")


class AppChoices(BaseModel):
    accounts: list[AppChoice] = Field(..., description="The accounts the sign-in gave. None is connected yet.")


class AppChoose(BaseModel):
    account_id: str = Field(..., min_length=1, max_length=200, description="The `id` of one of them.")


class AppReconnectRequest(BaseModel):
    return_to: str = Field("/#/apps", max_length=500, description="Where the browser comes back after the provider's sign-in: a path on this site.")


class AppAccountChange(BaseModel):
    label: str | None = Field(None, max_length=200, description="Your name for the account, 1 to 60 characters; null goes back to the provider's. Omit to keep it.")
    in_use: Literal[True] | None = Field(None, description="`true` makes it the account the agent uses for this app. To stop using it, choose another one.")


class AppDisconnected(BaseModel):
    revoked_at_provider: bool | None = Field(
        ..., description="`true`: the provider withdrew the access. `false`: it did not confirm, so it may still list it. `null`: it was not asked.")
    still_used: bool = Field(
        ..., description="With `null`: another account here acts through the same sign-in, and this provider withdraws all of them at once, so it was left in place.")


class AppDetailResponse(BaseModel):
    id: str
    name: str
    category: str
    description: str
    logo_url: str
    configured: bool
    method: Literal["oauth2", "secret"] = Field(..., description="`oauth2`: the provider's sign-in page. `secret`: the person pastes a token (a Telegram bot).")
    secret_label: str | None = Field(..., description="A `secret` app's field, for example `Bot token`; null for `oauth2`.")
    secret_help: str | None = Field(..., description="Where a person gets that secret; null for `oauth2`.")
    scopes_allowed: list[AppScope]
    can_manage_team: bool = Field(..., description="Whether this caller may connect, rename or remove the team's accounts (`CONNECTORS_ADMINS`).")
    accounts: AppAccounts
    tools: list[AppTool]


class ConnectorView(BaseModel):
    id: str = Field(..., description="The connector's id, for the routes below.")
    kind: Literal["slack"] = Field(..., description="What it sends through. Only Slack's incoming webhook today.")
    name: str = Field(..., description="What the person called it, for example the channel.")
    webhook_hint: str = Field(..., description="The last four characters of the stored webhook URL. The URL itself is never returned.")
    domains: list[str] = Field(..., description="The agents (domains) whose notices it carries; empty means every one.")
    enabled: bool = Field(..., description="A disabled connector is kept and sent nothing.")
    updated_by: str = Field(..., description="The person who last changed it.")
    updated_at: datetime = Field(..., description="When it was last changed.")


class ConnectorsResponse(BaseModel):
    connectors: list[ConnectorView] = Field(..., description="The tenant's connectors, oldest first.")
    can_edit: bool = Field(..., description="Whether this caller may create, change, delete or test one. A deployment can limit that to named people (`CONNECTORS_ADMINS`).")


class ConnectorCreate(BaseModel):
    kind: Literal["slack"] = Field("slack", description="What to send through.")
    name: str = Field(..., min_length=1, max_length=200, description="A label for the person, for example `#ops-alerts`. 60 characters after surrounding space is trimmed.")
    webhook_url: str = Field(..., min_length=1, max_length=300, description="A Slack incoming-webhook URL (`https://hooks.slack.com/services/...`). Any other host is refused. It is stored and never shown again.")
    domains: list[str] = Field(default_factory=list, max_length=20, description="The agents whose notices to send; empty means every one. Names are from `GET /v1/runtime`.")
    enabled: bool = Field(default=True, description="Send to it.")


class ConnectorUpdate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200, description="The label.")
    webhook_url: str | None = Field(None, min_length=1, max_length=300, description="Replace the stored webhook URL. Leave it out to keep the one stored (a client never has it to send back).")
    domains: list[str] = Field(default_factory=list, max_length=20, description="The agents whose notices to send; empty means every one.")
    enabled: bool = Field(default=True, description="Send to it.")


class ConnectorTestResult(BaseModel):
    delivered: bool = Field(..., description="Whether Slack took the test message.")
    detail: str | None = Field(None, description="Why not, in words that never include the webhook URL.")


class ErrorResponse(BaseModel):
    """The envelope the front door answers with, for an error the API itself reports over plain HTTP (the streaming routes report theirs as an `error` event)."""

    code: str = Field(
        ...,
        description="What went wrong, as a stable code a client can switch on. Ignore a value you do not know: the list grows.",
        json_schema_extra={"x-extensible-enum": [code.value for code in ErrorCode]},
    )
    message: str = Field(..., description="Written for the person; never an exception's text.")
    details: dict[str, Any] | None = Field(None, description="Extra fields for some codes.")


class SessionBusyResponse(ErrorResponse):
    """The one refusal a session's delete answers with. Its own model: a route that promised every code broke its clients whenever any code was added."""

    code: Literal["thread_busy"]


class IngestDeleteRequest(BaseModel):
    filename: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description=(
            "The file name the document was uploaded under, as `IngestUploadResult.filename` returned it (any directory part is dropped, as an upload drops it). "
            "The tenant is the caller's own and is never read from the request."
        ),
    )


class IngestDeleteResult(BaseModel):
    filename: str = Field(..., description="The file name that was deleted, after any directory part was dropped.")
    chunks_removed: int = Field(..., ge=0, description="How many of the tenant's chunks of this document were removed from the knowledge base.")
    objects_removed: int = Field(
        ...,
        ge=0,
        description="How many stored copies of the uploaded file were removed (one per upload of this name, best effort: a copy that could not be removed is not counted out).",
    )


class SessionSummary(BaseModel):
    thread_id: str = Field(..., description="Reuse as ChatRequest.thread_id to continue this session.")
    title: str = Field(..., description="The opening message that started this session, truncated.")
    created_at: datetime = Field(..., description="When this thread_id was first seen.")
    last_active_at: datetime = Field(..., description="Most recent turn on this thread_id.")
    domain: str | None = Field(default=None, description="Set when the list was asked for every domain (`?domain=*`).")
    shared: bool = Field(default=False, description="True for a conversation another person of the tenant owns, listed because `?shared=true` was asked and the caller's roles allow it (specs/031).")
    can_send: bool = Field(default=True, description="Whether the caller may continue this conversation. Always true for their own; for a shared one it follows their role and `SHARED_SESSION_READERS_CAN_CONTINUE`.")
    can_approve: bool = Field(default=True, description="Whether the caller may answer this conversation's approvals. Always true for their own; for a shared one, only an approver.")
    system_run: bool = Field(default=False, description="True for a conversation a deployment's pipeline started (a system run, specs/032), not a person.")
    labels: list[str] = Field(
        default_factory=list,
        description="What the event that started a system run was flagged with, from a closed vocabulary (for example `urgent`, `suspected_attack`); empty for a person's own.",
    )
    waiting: bool = Field(default=False, description="Whether the conversation is paused for a person's answer, as last recorded.")
    stopped: Literal["timeout", "cancelled", "error"] | None = Field(
        default=None,
        description="Why the last turn ended before it finished, as last recorded; null when it answered or paused. A system run has nobody watching its stream, so this "
        "is how a person learns it stopped (specs/034).",
    )
    mail_subject: str | None = Field(
        default=None,
        description="For a system run about a stored mail message: its subject, cleaned to one line and written by the sender (show it as text, never as HTML). Only for a caller who "
        "may work the team's mail in the run's domain (the rule `read_mail` applies); null otherwise, and then the title's reference is all there is to show (docs/CHANNEL_PATTERNS.md 178).",
    )


class TrailStep(BaseModel):
    """One tool call an answer made, as its `tool_start` and `tool_end` events said it. A specialist's call says whose it is."""

    call_id: str
    tool: str = Field(description="Not for a person: show `label`.")
    label: str
    subject: str | None = None
    tier: Tier | None = None
    subagent: str | None = None
    parent_call_id: str | None = Field(default=None, description="With `subagent`: the call that handed it the work. Show this step under that one.")
    auto_approved: bool = False
    outcome: str = Field(description="`ok`, `error` or `refused`. Ignore a value you do not know.", json_schema_extra={"x-extensible-enum": ["ok", "error", "refused"]})
    duration_ms: int | None = None
    summary: str | None = None


class AnswerTrail(BaseModel):
    """What an answer showed while it ran, kept when its turn ended (CHANNEL_PATTERNS.md 167): its steps, over any approval pause, and its `usage` event."""

    steps: list[TrailStep]
    worked_ms: int = Field(..., ge=0, description="Time the turn spent working, not counting a wait for an approval.")
    usage: UsageEvent | None = Field(default=None, description="The turn's `usage` event, as it was sent. Absent when it had none.")


class RunMail(BaseModel):
    """The message a system run is about, for a person who may read the team's mail (the rule the agent's `read_mail` applies: the runner and the domain's approvers; specs/034, Part 7).

    All of it was written by the sender. It is text to show, never an instruction: one line each, cut short, with control and direction characters removed."""

    subject: str = Field(..., description="One line, at most 200 characters. Empty when the message had none.")
    sender: str = Field(..., description="The address only, at most 254 characters. Empty when the message named none.")
    received_at: datetime | None = Field(default=None, description="When the message arrived.")


class RunStartView(BaseModel):
    """What a system run's opening says, in parts, for a client to lay out (the sentence in `text` stays for one that does not)."""

    playbook: str = Field(..., description="The playbook the run follows: a skill of the domain.")
    reference: str = Field(..., description="The item it is about: a cleaned id the pipeline chose, never anything the event's source wrote.")
    labels: list[str] = Field(default_factory=list, description="What the event was flagged with, from a vocabulary that only grows (`needs_reply`, `urgent`, ...). Ignore one you do not know.")
    mail: RunMail | None = Field(
        default=None,
        description="The message the item is, when the item is a stored mail message and the caller may read the team's mail. Absent for anyone else, and for an item that is not mail.",
    )
    trace_id: str | None = Field(
        default=None,
        description="The Langfuse trace of the run's first model turn (32 hex characters), to find the run there; absent when the run was not traced. Not a credential: Langfuse's own sign-in decides who may open it.",
    )
    trace_url: str | None = Field(
        default=None, description="A link a browser can open to that trace, only when the operator set `LANGFUSE_PUBLIC_URL`; absent otherwise (show the id)."
    )


class SessionMessage(BaseModel):
    index: int = Field(
        ...,
        ge=0,
        description="The message's position in the whole transcript, counted from 0: pass the smallest `index` of a page as `before` to read the page "
        "that precedes it.",
    )
    role: str = Field(
        ...,
        description='"user" or "assistant", or "system" for a compact_history '
        "breadcrumb noting that older turns were trimmed/summarized, and for a system run's opening (`origin`).",
    )
    text: str = Field(..., description="The message's text content.")
    message_id: str | None = Field(default=None, description="Present on an answer, and only there: what `POST /chat/feedback` names it by.")
    rating: Literal["up", "down"] | None = Field(default=None, description="This person's rating of the answer, when they gave one.")
    author: str | None = Field(default=None, description="Who wrote a user message in a shared conversation: their display name, or a short form of their id. Absent elsewhere (specs/031).")
    origin: Literal["system_run"] | None = Field(
        default=None,
        description="`system_run` on a system run's opening line (role `system`): the server's instruction to the agent, shown as who started the conversation and for what "
        "(specs/034). Absent elsewhere.",
    )
    start: RunStartView | None = Field(
        default=None, description="On that same line: the playbook, the item and the labels the sentence in `text` is made of, so a client can show them as parts. Absent elsewhere."
    )
    trail: AnswerTrail | None = Field(
        default=None, description="On an answer: what it showed while it ran. Absent for an answer written before trails were kept, or when they could not be read."
    )


class ConversationUsage(BaseModel):
    """What a conversation has used since it began: every model call, follow-up suggestions, summaries and delegated runs included. Not embeddings."""

    tokens: int = Field(..., description="Input and output tokens of those calls, the re-sent history included.")
    cost_usd: float | None = Field(default=None, description="Null when any of the calls had no price: unknown, not zero.")
    model_calls: int


class LastModelCall(BaseModel):
    """The conversation's latest call that wrote an answer. A provider's prompt cache lasts minutes, not a promised time, so a client says what happened and when."""

    input_tokens: int
    cached_input_tokens: int = Field(..., description="Of `input_tokens`, the part the provider served from its prompt cache. Zero also when the provider reports none.")
    at: datetime = Field(..., description="When the call finished.")


class ContextUsage(BaseModel):
    """What a conversation takes of the context window. Estimates: the model behind the gateway counts a little differently."""

    window_tokens: int = Field(..., description="The size a client shows as 100%.")
    compact_at_tokens: int = Field(
        ..., description="Past this much history (`message_tokens` + `tool_result_tokens` + `skill_tokens`), the next turn summarizes the earlier ones."
    )
    used_tokens: int = Field(..., description="The sum of the parts below; a part that is null adds nothing.")
    system_prompt_tokens: int | None = Field(default=None, description="Null until a model call in this conversation has recorded it.")
    tools_tokens: int | None = Field(default=None, description="The tool schemas the last call carried. Null as above.")
    message_tokens: int = Field(..., description="What the person and the agent said, tool calls and attached images included.")
    tool_result_tokens: int = Field(..., description="What tools returned. A long result from an earlier turn counts as the short note it is replaced by.")
    skill_tokens: int = Field(..., description="Skills searched for and loaded.")
    retrieved_tokens: int = Field(..., description="Documents and memories fetched for the latest turn.")
    summary_tokens: int = Field(..., description="The summary that stands for earlier turns.")
    conversation_usage: ConversationUsage | None = Field(default=None, description="Totals, not a size. Null when they cannot be read.")
    last_model_call: LastModelCall | None = Field(default=None, description="Null before any call, or when it cannot be read.")


class PendingApproval(BaseModel):
    tool_calls: list[dict[str, Any]] = Field(
        ..., description="The tool call(s) awaiting approval, same shape as the approval_required SSE event."
    )
    resumable: bool = Field(
        ...,
        description="False if this checkpoint's state_schema_version no longer matches the running "
        "build — approve/reject would be refused; the caller should show it as unresumable, not a working button.",
    )
    approval_id: str | None = Field(default=None, description="Send it with the answer. Null for a pause recorded by an older build.")
    items: list[ApprovalItem] = Field(default_factory=list, description="One per tool call, in order: the same as the `approval_required` event's.")
    approvable_by: ApprovableBy | None = Field(default=None, description="Set when only one person may answer: the owner of the account a call would act through.")
    trail: AnswerTrail | None = Field(
        default=None,
        description="What the turn did before it paused: its steps and the time it worked, the same shape an answer's `trail` has once the turn ends. Null when none was kept or it could not be read.",
    )


class LiveTurn(BaseModel):
    """The turn a worker is running in a conversation now (`GET /chat/sessions/{thread_id}/live`)."""

    request_id: str = Field(..., description="Read its events with `GET /chat/stream/{request_id}`, from the start: what it has done so far, then the rest as it happens.")


class PlaybookTool(BaseModel):
    name: str
    label: str = Field(..., description="What a person is told the tool is called, as on the runtime card.")
    state: Literal["ran", "waiting", "declined", "not_run"] = Field(
        default="not_run",
        description="This tool's own part in the step: `ran` (a call ran), `waiting` (one is in the pause), `declined` (a person said no to it, or a stop cancelled it) or "
        "`not_run`. A step that names several tools is `done` when one ran, so this says which.",
    )
    count: int = Field(default=0, ge=0, description="How many calls of it ran in the playbook's span.")


class PlaybookCall(BaseModel):
    """One call that ran for a step: what it was about and what it found, as the answer trail words them."""

    call_id: str = Field(..., description="The call's id, as on its `tool_start` event: unique, so a list of calls has a key.")
    tool: str
    label: str = Field(..., description="What a person is told the tool is called.")
    subject: str | None = Field(default=None, description="What the call was about, in a few words: a search's words, a page's address, a person's name.")
    summary: str | None = Field(default=None, description="What it found or did, in one line, when the tool says.")


class PlaybookStep(BaseModel):
    title: str = Field(..., description="The step's lead, as plain text.")
    when: str | None = Field(
        default=None,
        description="The skill's own words for when this step applies, set only for a step that does not always (its frontmatter's `when`). A `skipped` step with one is not a miss.",
    )
    tools: list[PlaybookTool] = Field(default_factory=list, description="The tools of this domain the step names. None: the step is `untracked`.")
    calls: list[PlaybookCall] = Field(
        default_factory=list, description="The calls of those tools that ran, in order, at most the latest six: the evidence behind a `done`, so a tick is never all there is."
    )
    status: Literal["done", "waiting", "declined", "skipped", "todo", "untracked"] = Field(
        ...,
        description="`done`: a tool it names ran (see `tools` for which). `waiting`: one is in the pause waiting for an approver. `declined`: a person said no to it (or a stop "
        "cancelled it). `skipped`: the turn ended and none of them ran, which is not proof the step was ignored (a draft reply needs no tool, and a step with a `when` may not "
        "have applied). `todo`: not yet. `untracked`: it names no tool, so the app cannot tell.",
    )


class PlaybookProgress(BaseModel):
    """How far the conversation's playbook has got (`GET /chat/sessions/{thread_id}/steps`): its numbered steps, read from the skill on disk, and what
    the tool calls so far show of each (docs/CHANNEL_PATTERNS.md 166)."""

    skill: str = Field(..., description="The playbook: a system run's own (from its opening), else the last skill this conversation loaded.")
    loaded: bool = Field(..., description="Whether the agent loaded it. False on a system run that has not, or that loaded another instead.")
    also_loaded: list[str] = Field(default_factory=list, description="Other skills the agent loaded in the same span.")
    phase: Literal["running", "waiting", "ended", "stopped"] = Field(
        ..., description="`running` (or queued), `waiting` for an approver, `ended` with an answer, or `stopped` before one (an error, a timeout, a stop)."
    )
    steps: list[PlaybookStep]


class WaitingApproval(BaseModel):
    """One of the caller's conversations that is waiting for a person (`GET /chat/approvals`)."""

    thread_id: str
    session_title: str
    domain: str = Field(..., description="The conversation's domain: send it as `X-Domain` to open or answer it.")
    approval_id: str | None = Field(default=None, description="Send it with the answer. Null for a pause recorded by an older build.")
    items: list[ApprovalItem] = Field(default_factory=list, description="The same as the `approval_required` event's.")
    resumable: bool = Field(..., description="False when this build cannot resume it: show it as unanswerable.")
    requested_at: datetime | None = None
    shared: bool = Field(default=False, description="True when the conversation is another person's, listed because `?shared=true` was asked and the caller holds an approver role (specs/031).")
    mail_subject: str | None = Field(
        default=None, description="As `SessionSummary.mail_subject`: the subject of the mail a system run is about, for a caller who may work the team's mail; otherwise null."
    )


class RuntimeTool(BaseModel):
    name: str
    label: str
    tier: Tier
    auto_approve: bool = Field(default=False, description="An `autonomous` turn runs it without asking, in this deployment.")


class RuntimeAgent(BaseModel):
    id: str = Field(..., description="Send it as `X-Domain`.")
    display_name: str
    description: str
    icon: str | None = None
    audience: Literal["staff", "public"] = Field(..., description="Who the agent is built for: the team (`staff`) or a customer (`public`).")
    tools: list[RuntimeTool]


class RuntimeApprovals(BaseModel):
    required_for: list[str] = Field(..., description="The tiers a person always approves.")
    modes: list[str] = Field(..., description="Request flags that make a turn stricter.")
    auto_approve: bool


class RuntimeCapabilities(BaseModel):
    """What the runtime can do. False is a statement: the control does not exist."""

    streaming: str
    resume_stream: bool
    sessions: bool
    approvals: RuntimeApprovals
    cancel: bool
    steer: bool
    queued_followups: bool
    images: bool
    citations: bool
    usage: bool
    idempotency: list[str]


class RuntimeAuth(BaseModel):
    mode: str = Field(..., description="`identity` (a bearer token through the front door) or `headers` (development).", json_schema_extra={"x-extensible-enum": ["identity", "headers"]})
    door: bool


class RuntimeCard(BaseModel):
    """`GET /v1/runtime`: a static description of this deployment (specs/025)."""

    runtime: str
    version: str = Field(..., description="The API contract's version, the same as the OpenAPI document's.")
    api: str = Field(..., description="Where the OpenAPI document is.")
    agents: list[RuntimeAgent]
    capabilities: RuntimeCapabilities
    auth: RuntimeAuth


class HealthResponse(BaseModel):
    status: str = "ok"


class ReadinessResponse(BaseModel):
    """GET /health/ready's body — see app/adapters/inbound/api/health.py's module docstring for
    why this is a separate question from GET /health's liveness probe."""

    status: str = Field(..., description='"ready" if every check passed, else "degraded".')
    checks: dict[str, bool] = Field(
        ..., description="Per-dependency reachability (app/adapters/inbound/api/health.py::check_dependencies)."
    )
    warnings: list[str] = Field(
        default_factory=list,
        description=(
            "Conditions worth a person's attention that do NOT make the API unready: an embedding-identity mismatch (retrieval from that "
            "collection is refused and degrades, but turns still run), a legacy collection adopted without proof, an ML-service model "
            "that is down. Never changes `status` or the HTTP code."
        ),
    )


class BudgetStatus(BaseModel):
    """One spend limit that applies to the caller, with how much of it is used."""

    scope: str = Field(..., description='"tenant" (the whole organisation) or "principal" (this caller alone).')
    window: str = Field(..., description='"day" (rolling 24h) or "month" (the calendar month, UTC).')
    limit_usd: float = Field(..., description="The cap, after any per-tenant or per-person override.")
    spent_usd: float = Field(..., description="Recorded spend inside the window.")
    remaining_usd: float = Field(
        ..., description="What is left, counting in-flight turns for a tenant limit; never below 0."
    )
    resets_at: datetime | None = Field(
        None, description="When a monthly window next starts from zero; null for the rolling day."
    )


class CreditBalance(BaseModel):
    """The caller's tenant's wallet (packages/billing/src/credit_billing/credits.py). Exact decimals, serialised as strings:
    a JSON number would round-trip through a float and a balance must not drift."""

    available: Decimal = Field(
        ..., description="What may still be consumed right now: live (unexpired) credits minus any debt. Can be negative."
    )
    debt: Decimal = Field(..., description="Credits consumed beyond the balance, repaid first by the next grant; 0 if none.")
    ledger: Decimal = Field(
        ..., description="Every lot including expired ones not yet swept, plus debt: the ledger's own total."
    )
    enforced: bool = Field(
        ..., description="Whether a turn is refused (insufficient_credits) when `available` is not positive."
    )


class UsageResponse(BaseModel):
    """GET /usage's body — this caller's tenant, all-time plus the same
    rolling-24h number budgets.check_tenant_daily checks, so a caller can see
    how close they are to the daily budget without getting refused first."""

    total_tokens: int = Field(..., description="All-time tokens recorded for this tenant.")
    total_cost_usd: float = Field(..., description="All-time cost (USD) recorded for this tenant.")
    last_24h_cost_usd: float = Field(
        ..., description="Cost recorded in the last rolling 24h — what the daily budget check sees."
    )
    daily_budget_usd: float = Field(
        ..., description="MAX_COST_USD_PER_TENANT_PER_DAY — the ceiling last_24h_cost_usd is checked against."
    )
    budgets: list[BudgetStatus] = Field(
        default_factory=list,
        description=(
            "Every spend limit that applies to THIS caller — the tenant's and the caller's own, "
            "overrides included — with how much is used, so they can see how close they are "
            "before being refused. Only the caller's own personal figures; never another person's."
        ),
    )
    credits: CreditBalance | None = Field(
        None,
        description=(
            "The tenant's credit wallet, or null when the deployment has credits off or this tenant has "
            "no wallet (it is then never charged or gated). Tenant-wide, like the cost figures above."
        ),
    )


class SystemRunRequest(BaseModel):
    """One event for a deployment's own pipeline (a mail watcher) to have the agent work, with no person asking (specs/032). The server builds the turn's first message from
    these fields and nothing else: the event's own text (a mail's subject or body) is not accepted and never reaches the model as an instruction."""

    model_config = ConfigDict(extra="forbid")  # the event's own text has nowhere to go: a field this does not name is a 422, not silently dropped

    playbook: str = Field(..., pattern=PLAYBOOK_PATTERN, description="The name of one of the domain's own skills (`GET /v1/runtime` lists a domain's), which the agent follows for this event.")
    ref: str = Field(
        ...,
        pattern=REF_PATTERN,
        description="The source's own id for the event (a mail's id): letters, digits and `._-`, at most 64. The same playbook and reference in the same domain is one run, however often it is sent.",
    )
    labels: list[Label] = Field(
        default_factory=list,
        max_length=len(LABELS),
        description="What the pipeline's checks decided, from a closed list; nothing else is accepted. The agent is told them as the words they are.",
    )
    autonomous: bool = Field(
        default=False,
        description=(
            "Ask for autonomous mode (constitution Principle II): only honoured in a domain the operator named for it (`SYSTEM_RUN_AUTONOMOUS_DOMAINS`), and then only for the "
            "writes `AUTO_APPROVE_TOOLS` lists. It can only LOWER what the operator allowed: a pipeline that suspects an attack leaves it false."
        ),
    )


class SystemRunResponse(BaseModel):
    thread_id: str = Field(description="The team's conversation for this event: derived from the playbook and reference, and open to the people of the domain who hold a role there.")
    request_id: str | None = Field(default=None, description="The turn's job id; absent when an earlier request already started this event's run and this one cannot name it.")
    started: bool = Field(description="False when this event had already started a run: nothing ran now.")


class Notice(BaseModel):
    id: int = Field(..., description="Stable for this notice: a client keeps the ids it has shown to tell a new one.")
    domain: str | None = Field(default=None, description="The domain it is about; null for the tenant's own (the mail watcher's alerts and digest).")
    channel: str = Field(..., description="The team channel it was posted to (for example `mailbox-alerts`, `support-escalations`).")
    severity: Literal["info", "critical"] = Field(..., description="`critical`: someone should look now (a suspected attack, a watcher that cannot read the inbox).")
    text: str = Field(..., description="What was posted, as plain text.")
    thread_id: str | None = Field(default=None, description="The conversation it is about, when it is about one: open it with the session routes.")
    created_at: datetime


class KnowledgeSource(BaseModel):
    fact_id: str | None = Field(default=None, description="Names this quote in `GET /v1/knowledge/documents/{document_id}`.")
    document_id: str | None = Field(default=None, description="Null when this caller may not open the document.")
    title: str | None = Field(default=None, description="The document's name.")
    quote: str | None = Field(default=None, description="The document's own words, copied by code and never by a model.")


class KnowledgeEarlier(BaseModel):
    statement: str


class KnowledgeMention(BaseModel):
    """Another page's title, as it stands in a line."""

    page_id: str
    words: str


class KnowledgeLine(BaseModel):
    """One line of a knowledge page."""

    fact_id: str
    statement: str
    effective_on: str | None = Field(default=None, description="The date its source names, when it replaced something.")
    before: list[KnowledgeEarlier] = Field(default_factory=list, description="What it replaced; no longer valid.")
    said_by: str | None = Field(default=None, description="Who stated it, for a line no document holds.")
    sources: list[KnowledgeSource] = Field(default_factory=list)
    section: str | None = Field(default=None, description="The heading it stands under in its document. Lines of one section follow each other.")
    mentions: list[KnowledgeMention] = Field(default_factory=list, description="Pages this caller may read whose title is in the statement, each at its first mention on the page.")


class KnowledgeFact(BaseModel):
    """A fact as a knowledge editor sees it."""

    id: str
    page_id: str
    page_title: str
    statement: str
    state: Literal["waiting", "accepted", "rejected", "replaced", "repeat"]
    relation: Literal["new", "same", "replaces", "conflicts"] = Field(..., description="What it does to the fact `other`, as a model read it and code checked it.")
    other: "KnowledgeFact | None" = Field(default=None, description="The known fact it is about, to show side by side.")
    document_id: str | None = None
    document_title: str | None = None
    quote: str | None = None
    effective_on: date | None = None
    said_by: str | None = None
    gone: bool = Field(default=False, description="The newest version of its document no longer says it, so it is off the page until somebody decides.")
    created_at: datetime | None = None


class KnowledgePage(BaseModel):
    id: str
    title: str
    domains: list[str] | None = Field(default=None, description="Whose assistants are answered from it; null is every staff assistant.")
    question: str | None = Field(default=None, description="The question it was started from.")
    published_version: int | None = None
    accepted: int = 0
    waiting: int = 0
    conflicts: int = Field(default=0, description="Waiting facts that contradict or replace a known one.")
    gone: int = Field(default=0, description="Lines whose document no longer says them.")
    unsourced: int = Field(default=0, description="Lines a person stated and no document holds.")
    unpublished_changes: bool = False
    updated_at: datetime | None = None


class KnowledgePageList(BaseModel):
    can_edit: bool = Field(..., description="Whether this caller is a knowledge editor.")
    reads_documents: bool = Field(..., description="Whether uploaded documents are read into facts here (`KNOWLEDGE_PAGE_DOMAINS`).")
    pages: list[KnowledgePage] = Field(default_factory=list, description="By title. Only published pages for anyone who is not an editor.")


class KnowledgeVersion(BaseModel):
    version: int
    published_by: str = Field(..., description="`system` when a line was taken off because its document changed or was deleted.")
    published_at: datetime
    reason: str


class KnowledgePageDetail(BaseModel):
    can_edit: bool
    page: KnowledgePage
    lines: list[KnowledgeLine] = Field(default_factory=list, description="What is published. Empty for a page that is not.")
    published_at: datetime | None = None
    published_by: str | None = None
    draft: list[KnowledgeLine] | None = Field(default=None, description="What publishing now would make of it. Editors only.")
    facts: list[KnowledgeFact] = Field(default_factory=list, description="What waits for a decision here. Editors only.")
    versions: list[KnowledgeVersion] = Field(default_factory=list, description="The latest 20. Editors only.")


class KnowledgePageStart(BaseModel):
    title: str = Field(..., min_length=1, max_length=80)
    question: str | None = Field(default=None, max_length=300, description="The question people ask that no document answers.")
    domains: list[Annotated[str, Field(min_length=1, max_length=100)]] | None = Field(default=None, max_length=50, description="Whose assistants read it; null is every staff assistant.")


class KnowledgePageRename(BaseModel):
    title: str = Field(..., min_length=1, max_length=80)


class KnowledgePagePublish(BaseModel):
    expected_version: int | None = Field(default=None, description="The `published_version` the editor saw; null for a page that is not published. Another one answers 409.")


class KnowledgeStatement(BaseModel):
    statement: str = Field(..., min_length=1, max_length=300)


class KnowledgeDecision(BaseModel):
    decision: Literal["accept", "reject", "reopen"] = Field(..., description="`reopen` takes back an accept or a reject, and what the accept replaced.")
    statement: str | None = Field(default=None, min_length=1, max_length=300, description="With `accept`: the editor's own wording.")
    page_id: str | None = Field(default=None, max_length=64, description="With `accept`: another page of the same audience.")
    replaces: bool = Field(default=False, description="With `accept`: the fact `other` is no longer valid. Without it both stand.")


class KnowledgeReview(BaseModel):
    can_edit: bool
    facts: list[KnowledgeFact] = Field(default_factory=list, description="What waits for a decision, in the order it was read; at most 300.")
    more: bool = Field(default=False, description="There are more than were sent.")


class KnowledgeDocumentStatus(BaseModel):
    id: str
    title: str
    domains: list[str] | None = None
    status: Literal["waiting", "reading", "read", "failed"]
    queued_at: datetime | None = None
    read_at: datetime | None = None
    facts: int = 0
    dropped: int = Field(default=0, description="Proposals the checks refused.")
    unread: int = Field(default=0, description="Sentences past the limit for one document: nobody read them, though they are searchable.")
    changed: bool = Field(default=False, description="It replaced an earlier version.")
    error: str | None = None


class KnowledgeDocumentList(BaseModel):
    can_edit: bool
    documents: list[KnowledgeDocumentStatus] = Field(default_factory=list, description="The newest version of each, latest first; at most 200.")


class KnowledgeBlock(BaseModel):
    """A heading, a paragraph, one item of a list or one row of a table."""

    kind: Literal["heading", "text", "bullet", "number", "row"]
    level: int | None = Field(default=None, description="A heading's, from 1.")
    first: int = Field(..., description="The number of its first sentence in the document; the others follow.")
    sentences: list[str] = Field(..., description="As written, credentials masked. A table row keeps its bars and a numbered item its number.")


class KnowledgeQuote(BaseModel):
    """Sentences of a document that a published page quotes."""

    fact_id: str
    page_id: str
    page_title: str
    first: int
    last: int


class KnowledgeDocumentText(BaseModel):
    """A document to read, and where the published pages quote it."""

    id: str = Field(..., description="Its newest version, which may not be the one asked for.")
    title: str
    domains: list[str] | None = None
    queued_at: datetime | None = None
    unread: int = Field(default=0, description="Sentences past the limit for one document, which are not here.")
    can_edit: bool
    blocks: list[KnowledgeBlock] = Field(default_factory=list)
    quotes: list[KnowledgeQuote] = Field(default_factory=list, description="In the document's order.")


class KnowledgePageChanges(BaseModel):
    page: KnowledgePage
    facts: list[KnowledgeFact]


class KnowledgeDocumentChanges(BaseModel):
    """What one document says, by the page it says it on."""

    document: KnowledgeDocumentStatus
    pages: list[KnowledgePageChanges] = Field(default_factory=list, description="Every page it touches; first those where it contradicts, changes or no longer supports a line.")


class KnowledgeLink(BaseModel):
    a: str
    b: str
    documents: list[str] = Field(default_factory=list, description="The documents that say something on both pages.")
    conflicts: int = Field(default=0, description="Waiting facts of one that change or contradict the other. Editors only.")


class KnowledgeRelated(BaseModel):
    page_id: str
    title: str
    names_this: bool = Field(default=False, description="One of its lines has this page's title.")
    documents: list[str] = Field(default_factory=list, description="The documents that say something on both pages.")
    conflicts: int = Field(default=0, description="Waiting facts of one that change or contradict the other. Editors only.")


class KnowledgeRelatedList(BaseModel):
    pages: list[KnowledgeRelated] = Field(default_factory=list, description="Those that name this page first, then by how much they share; at most 12.")


class KnowledgeHitLine(BaseModel):
    fact_id: str
    statement: str


class KnowledgeHit(BaseModel):
    page_id: str
    title: str
    lines: list[KnowledgeHitLine] = Field(..., description="The first three lines with the words.")
    more: int = Field(default=0, description="How many more of its lines have them.")


class KnowledgeSearch(BaseModel):
    hits: list[KnowledgeHit] = Field(default_factory=list, description="Published pages, the one with most such lines first; at most 20.")


class KnowledgeMap(BaseModel):
    can_edit: bool
    pages: list[KnowledgePage] = Field(default_factory=list)
    links: list[KnowledgeLink] = Field(default_factory=list)


class KnowledgeDraft(BaseModel):
    """A fact somebody stated in a conversation. Not stored."""

    statement: str
    quote: str = Field(..., description="The person's own words, copied by code.")
    said_by: str
    page_title: str
    relation: Literal["new", "same", "replaces", "conflicts"]
    other: KnowledgeFact | None = Field(default=None, description="The known fact it is about.")


class KnowledgeDraftRequest(BaseModel):
    thread_id: str = Field(..., min_length=1, max_length=200)


class KnowledgeDraftList(BaseModel):
    drafts: list[KnowledgeDraft] = Field(default_factory=list, description="Empty when the people in the conversation settled nothing.")


class KnowledgeDraftChoice(BaseModel):
    statement: str = Field(..., min_length=1, max_length=300)
    quote: str = Field(..., min_length=1, max_length=4_000)
    page_title: str = Field(..., min_length=1, max_length=80)
    relation: Literal["new", "same", "replaces", "conflicts"] = "new"
    other_id: str | None = Field(default=None, max_length=64, description="The known fact the draft was shown beside, so the review shows it there too.")


class KnowledgeDraftKeep(KnowledgeDraftRequest):
    drafts: list[KnowledgeDraftChoice] = Field(..., min_length=1, max_length=50)


class KnowledgeDraftsKept(BaseModel):
    kept: int = Field(..., description="How many now wait on the review list. One the conversation does not say, or that is there already, is not counted.")


class NoticeList(BaseModel):
    notices: list[Notice] = Field(default_factory=list, description="Critical first, then newest first; at most 50, kept 30 days.")

