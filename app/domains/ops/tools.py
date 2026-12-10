"""Tools for the internal ops-bot domain (app/domains/ops/domain.py):
`fetch_metrics_summary` pulls operational metrics (ops/metrics_client.py)
and flags threshold breaches; `post_to_team_channel` is this repo's first
real use of the `outward` capability; `log_incident`/`list_recent_incidents`/
`resolve_incident` give an investigation a durable record (ops/store.py,
`ops_incidents`) instead of only a one-off channel post.

Ctx is required (fail-closed, like every tool here). The metrics are the
app's own and have no tenant, so for them `ctx` proves "a legitimate caller."
Incidents are each tenant's (docs/ACCESS_PATTERNS.md 155): every incident tool
passes `ctx["tenant"]`, never an argument, and `log_incident` stamps
`ctx["principal"]` as who opened it. See app/domains/shared/policy.py for why
`ActionAllowlistPolicy` still fits.

All tools are `async def`, matching app/agent/tools/builtin.py's async-first
design (store queries, HTTP clients, and the sandbox MCP session all await
real I/O).
"""
import re
from typing import Annotated, Any, cast

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import InjectedToolCallId, tool
from pydantic import BaseModel, Field, field_validator

from app.core.security import SecurityCtx, valid_ctx
from app.core.tool_idempotency import idempotent
from app.core.tool_runtime import NO_CTX_REFUSAL, arun_with_timeout
from app.core.tool_schema import ToolArgs
from app.core.untrusted import frame_untrusted
from app.domains.ops.mail_review import make_mail_review_tools
from app.domains.ops.ports import incident_store
from app.domains.ops.usecases import (
    OPS_POLICY,
    fetch_metrics_summary_impl,
    list_recent_incidents_impl,
)
from app.domains.ops.verdict import NEXT_STEP, Verdict
from app.domains.shared import sandbox_session
from app.domains.shared.mail_tools import make_mail_tools
from app.domains.shared.web_search import make_web_search_tool
from app.ports.outbound.notify import team_channel
from app.ports.outbound.web import CRAWL_TOOL_TIMEOUT_SECONDS, page_renderer


def ctx_from_config(config: RunnableConfig | None) -> SecurityCtx | None:
    if not config:
        return None
    return config.get("configurable", {}).get("ctx")


def ctx_or_refuse(config: RunnableConfig | None, action: str) -> SecurityCtx | None:
    ctx = ctx_from_config(config)
    if not valid_ctx(ctx) or not OPS_POLICY.permit(action, ctx):
        return None
    return ctx


class FetchMetricsSummaryArgs(BaseModel):
    pass


@tool(args_schema=FetchMetricsSummaryArgs)
async def fetch_metrics_summary(config: RunnableConfig) -> str:
    """Fetch this app's current operational metrics (turn error rate,
    latency, tool error rate, moderation blocks, rate limiting, retrieval
    degradation, checkpoint issues) and flag anything past its
    alert-matching threshold. Read-only — pulls from Prometheus, changes
    nothing."""
    ctx = ctx_or_refuse(config, "fetch_metrics")
    if ctx is None:
        return NO_CTX_REFUSAL
    return await arun_with_timeout(fetch_metrics_summary_impl)


# What an unwritten message looks like. Real bug, found live: "post a summary of current latency" sent "Current latency metrics: [insert details here]."
_PLACEHOLDER_RE = re.compile(r"\[(?:insert|fill|add|your|placeholder)\b[^\]]*\]|<(?:insert|fill|your)\b[^>]*>|\{\{[^}]*\}\}", re.IGNORECASE)


class PostToTeamChannelArgs(BaseModel):
    channel: str = Field(..., description="Which team channel, e.g. 'ops-digest' or 'ops-alerts'.")
    message: str = Field(..., description="The message to post.")
    tool_call_id: Annotated[str, InjectedToolCallId]

    @field_validator("channel", "message")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("must not be empty")
        return v

    @field_validator("message")
    @classmethod
    def _written(cls, v: str) -> str:
        if _PLACEHOLDER_RE.search(v):
            raise ValueError("message still holds a placeholder: fetch the real values first (fetch_metrics_summary) and write them in")
        return v


async def _post_to_team_channel_impl(channel: str, message: str, tenant: str) -> str:
    return await team_channel.get().post(channel, message, tenant=tenant, domain="ops")


@tool(args_schema=PostToTeamChannelArgs)
async def post_to_team_channel(
    channel: str, message: str, config: RunnableConfig, tool_call_id: Annotated[str, InjectedToolCallId]
) -> str:
    """Post a message to a team channel — e.g. a metrics digest or an
    anomaly you found during an investigation. This reaches people outside
    this conversation, unlike the read-only fetch_metrics_summary, so it
    always requires human approval before it runs. The message is what
    people will read:
    fetch whatever numbers it reports FIRST, and never post a placeholder."""
    ctx = ctx_or_refuse(config, "post_to_channel")
    if ctx is None:
        return NO_CTX_REFUSAL
    return await idempotent(
        tool_call_id=tool_call_id,
        ctx=ctx,
        config=config,
        tool_name="post_to_team_channel",
        fn=lambda: arun_with_timeout(_post_to_team_channel_impl, channel, message, ctx["tenant"]),
    )


class LogIncidentArgs(ToolArgs):
    summary: str = Field(..., description="Short summary of what's wrong.")
    # Required but nullable (see ToolArgs).
    detail: str | None = Field(
        ..., description="The specific numbers/evidence behind this incident. Pass null if there is none."
    )
    tool_call_id: Annotated[str, InjectedToolCallId]

    @field_validator("summary")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("summary must not be empty")
        return v


async def _log_incident_impl(
    summary: str, detail: str | None, ctx: SecurityCtx, tool_call_id: str
) -> str:
    incident_id = await incident_store.get().log_incident(ctx["tenant"], ctx["principal"], summary, detail, tool_call_id=tool_call_id)
    return f"Incident #{incident_id} logged: {summary}"


@tool(args_schema=LogIncidentArgs)
async def log_incident(
    summary: str,
    config: RunnableConfig,
    tool_call_id: Annotated[str, InjectedToolCallId],
    detail: str | None = None,
) -> str:
    """Record a real anomaly found during an investigation as a durable
    incident — use this once you've confirmed something is actually wrong
    (past its alert-matching threshold), not for every routine check."""
    ctx = ctx_or_refuse(config, "log_incident")
    if ctx is None:
        return NO_CTX_REFUSAL
    return await idempotent(
        tool_call_id=tool_call_id,
        ctx=ctx,
        config=config,
        tool_name="log_incident",
        fn=lambda: arun_with_timeout(_log_incident_impl, summary, detail, ctx, tool_call_id),
    )


class RecordVerdictArgs(BaseModel):
    verdict: Verdict = Field(
        ...,
        description="confirmed_ours: our own readings are past their threshold in a way that fits the symptom. confirmed_vendor: the vendor's own page reports a current "
        "incident for the service. already_tracked: an open incident covers it. unconfirmed: nothing confirms it. contradicted: our readings are healthy and the vendor's page "
        "shows no incident.",
    )
    evidence: str = Field(..., description="The readings, pages and counts the verdict rests on, in a sentence or two.")

    @field_validator("evidence")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("evidence must not be empty")
        return v


@tool(args_schema=RecordVerdictArgs)
async def record_verdict(verdict: Verdict, evidence: str, config: RunnableConfig) -> str:
    """Record the ONE verdict on an incident report, with the evidence behind it, before anything is written. An incident and a team post are refused
    until a confirmed verdict is on record. Changes nothing else."""
    ctx = ctx_or_refuse(config, "record_verdict")
    if ctx is None:
        return NO_CTX_REFUSAL
    return f"Verdict recorded: {verdict}. {NEXT_STEP[verdict]}"


class ListRecentIncidentsArgs(ToolArgs):
    status: str | None = Field(..., description="Filter: 'open' or 'resolved'. Pass null for both.")


@tool(args_schema=ListRecentIncidentsArgs)
async def list_recent_incidents(config: RunnableConfig, status: str | None = None) -> str:
    """List recently logged incidents, most recent first — use this to
    check whether something happening now has happened before. Read-only —
    changes nothing."""
    ctx = ctx_or_refuse(config, "list_recent_incidents")
    if ctx is None:
        return NO_CTX_REFUSAL
    # Framed here, not in the use case: the MCP server returns the same text to its own clients. A summary can quote a vendor's page.
    return frame_untrusted(await arun_with_timeout(list_recent_incidents_impl, ctx["tenant"], status))


class ResolveIncidentArgs(BaseModel):
    incident_id: int = Field(..., description="The incident number to resolve.")
    resolution: str = Field(..., description="What fixed it, or why it's no longer a concern.")
    tool_call_id: Annotated[str, InjectedToolCallId]

    @field_validator("resolution")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("resolution must not be empty")
        return v


async def _resolve_incident_impl(incident_id: int, resolution: str, ctx: SecurityCtx) -> str:
    updated = await incident_store.get().resolve_incident(ctx["tenant"], incident_id, resolution)
    if not updated:
        return f"No incident #{incident_id} found to resolve. Call list_recent_incidents with status 'open' to find the right number, then resolve that one."
    return f"Incident #{incident_id} resolved: {resolution}"


@tool(args_schema=ResolveIncidentArgs)
async def resolve_incident(
    incident_id: int, resolution: str, config: RunnableConfig, tool_call_id: Annotated[str, InjectedToolCallId]
) -> str:
    """Mark a previously logged incident resolved, with what fixed it or
    why it's no longer a concern. If the person did not give the incident
    number, call list_recent_incidents with status 'open' first and use the
    number it shows: never guess one."""
    ctx = ctx_or_refuse(config, "resolve_incident")
    if ctx is None:
        return NO_CTX_REFUSAL
    return await idempotent(
        tool_call_id=tool_call_id,
        ctx=ctx,
        config=config,
        tool_name="resolve_incident",
        fn=lambda: arun_with_timeout(_resolve_incident_impl, incident_id, resolution, ctx),
    )


class CheckVendorStatusPageArgs(BaseModel):
    url: str = Field(..., description="A vendor/dependency's public status page (https:// only).")
    tool_call_id: Annotated[str, InjectedToolCallId]


async def _check_vendor_status_page_impl(url: str) -> str:
    # Page text is untrusted data (the promise app/core/prompt_rules.py makes about tool results).
    return frame_untrusted(await page_renderer.get().render(url))


@tool(args_schema=CheckVendorStatusPageArgs)
async def check_vendor_status_page(
    url: str, config: RunnableConfig, tool_call_id: Annotated[str, InjectedToolCallId]
) -> str:
    """Read a vendor/upstream-dependency's public status page LIVE (real
    headless-browser render) — use this to check whether an anomaly you
    found via fetch_metrics_summary correlates with a known incident on
    their side before opening one of your own with log_incident. A result
    coming back at all means the URL WAS valid and the fetch succeeded —
    if the page's content doesn't look like a status page (no incident
    history, no uptime numbers), say that plainly rather than telling the
    user the URL itself was invalid; that's a different, false claim about
    a call that actually worked. For the
    full worked procedure (crawl their page, compute real stats from it
    in the sandbox, cross-reference our own incident history, decide
    whether to log a new incident), use_skill("vendor-incident-postmortem")
    has the whole thing — don't freehand it from scratch. Short version:
    pass this page's own text into run_python_in_sandbox to compute real
    stats from their own incident history (frequency, total downtime
    window); to check whether THIS SPECIFIC vendor has come up in OUR
    OWN incident log before, that's what the vendor-history-researcher
    subagent (run_subagent) is for — a different, more targeted question
    than metrics-researcher's own "what does current telemetry look
    like." Reaches the open internet, so it always requires human approval
    before it runs, same as post_to_team_channel."""
    ctx = ctx_or_refuse(config, "check_vendor_status")
    if ctx is None:
        return NO_CTX_REFUSAL
    return await idempotent(
        tool_call_id=tool_call_id,
        ctx=ctx,
        config=config,
        tool_name="check_vendor_status_page",
        fn=lambda: arun_with_timeout(
            _check_vendor_status_page_impl, url, _timeout_seconds=CRAWL_TOOL_TIMEOUT_SECONDS
        ),
    )


# The discovery half of check_vendor_status_page: finds the vendor's status page it then reads (app/domains/shared/web_search.py says why).
web_search = make_web_search_tool(OPS_POLICY, then_read_with="check_vendor_status_page")

# The two read-only tools a mail run reads its item with (specs/033, app/domains/shared/mail_tools.py); the playbook `mail-incident-report` uses them.
_MAIL_TOOLS = make_mail_tools(OPS_POLICY, "ops")
# The three the weekly review adds (specs/033 "Scenario B"): the week as counts, the senders that wrote often, one sender's history. Read-only, team-only.
_MAIL_REVIEW_TOOLS = make_mail_review_tools(OPS_POLICY)


def _thread_id_from_config(config: RunnableConfig | None) -> str:
    return cast("str", (config or {}).get("configurable", {}).get("thread_id", "unknown"))


# Three narrow tools over OpenSandbox's raw MCP catalog
# (sandbox_session.py, pattern 50), not the raw ~19-tool catalog itself —
# a small model given that directly produced reproducible failures (see
# sandbox_session.py's docstring). Same flat 1-3-field shape as every
# other tool here; sandbox lifecycle is handled in sandbox_session.py.
#
# Always defined and in TOOLS/TOOL_CAPABILITIES below, NOT gated on
# opensandbox-mcp's reachability at import time — an earlier version did
# that and cached an empty tool set forever if the process booted before
# opensandbox-server finished starting (no self-healing short of a
# restart). Each impl instead calls
# sandbox_session.load_raw_sandbox_tools() fresh per call and raises a
# catchable error if still empty.


class RunCommandInSandboxArgs(BaseModel):
    command: str = Field(..., max_length=sandbox_session.SANDBOX_ARG_LIMIT, description="A shell command to run, e.g. a Python one-liner or script.")
    tool_call_id: Annotated[str, InjectedToolCallId]

    @field_validator("command")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("command must not be empty")
        return v


async def _raw_sandbox_tools_or_raise() -> dict[str, Any]:
    raw = await sandbox_session.load_raw_sandbox_tools()
    if not raw:
        raise sandbox_session.SandboxCallFailedError(
            "OpenSandbox is not reachable right now (opensandbox-mcp/opensandbox-server may still be "
            "starting, or the sandbox profile isn't running) — try again in a moment."
        )
    return raw


async def _run_command_in_sandbox_impl(command: str, thread_id: str, ctx: SecurityCtx) -> str:
    return await sandbox_session.run_command_in_sandbox_impl(
        command, thread_id, await _raw_sandbox_tools_or_raise(), tenant=ctx["tenant"]
    )


@tool(args_schema=RunCommandInSandboxArgs)
async def run_command_in_sandbox(
    command: str, config: RunnableConfig, tool_call_id: Annotated[str, InjectedToolCallId]
) -> str:
    """Run a shell command inside an isolated, disposable sandbox —
    use this for grep/diff/cat and other plain shell tasks (diffing two
    configs, reading a file with `cat <path>`). For actual PYTHON
    computation — recomputing a statistic, parsing a pasted log dump —
    use run_python_in_sandbox instead, not this tool: it takes your
    script as a plain parameter, with no shell quoting to get right and
    no separate write-then-run dance. Passing Python source here via
    `python -c '...'` is exactly the mistake run_python_in_sandbox
    exists to make impossible — any quote or apostrophe in your code
    (a dict literal, an f-string) collides with the shell's own
    quoting and silently breaks the script. For the full worked procedure that combines this
    with a live crawl and a subagent lookup, call
    use_skill("vendor-incident-postmortem") BEFORE writing anything —
    it walks through the whole investigation end to end, don't
    freehand it. One sandbox is created
    automatically per investigation and reused for every call in it —
    you never create, connect to, or track a sandbox yourself, just
    describe the command. Don't `pip install` anything — numpy and
    pandas are already available (Python standard library plus those
    two), so use them directly for anything beyond plain arithmetic.
    Reaches an external service — always requires human approval
    before it runs."""
    ctx = ctx_or_refuse(config, "run_command_in_sandbox")
    if ctx is None:
        return NO_CTX_REFUSAL
    return await idempotent(
        tool_call_id=tool_call_id,
        ctx=ctx,
        config=config,
        tool_name="run_command_in_sandbox",
        fn=lambda: arun_with_timeout(
            _run_command_in_sandbox_impl,
            command,
            _thread_id_from_config(config),
            ctx,
            _timeout_seconds=sandbox_session.SANDBOX_CALL_TIMEOUT_SECONDS,
        ),
    )


class RunPythonInSandboxArgs(BaseModel):
    script: str = Field(..., max_length=sandbox_session.SANDBOX_ARG_LIMIT, description="Python source code to run, as plain text (not a shell command).")
    tool_call_id: Annotated[str, InjectedToolCallId]

    @field_validator("script")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("script must not be empty")
        return v


async def _run_python_in_sandbox_impl(script: str, thread_id: str, ctx: SecurityCtx) -> str:
    return await sandbox_session.run_python_in_sandbox_impl(
        script, thread_id, await _raw_sandbox_tools_or_raise(), tenant=ctx["tenant"]
    )


@tool(args_schema=RunPythonInSandboxArgs)
async def run_python_in_sandbox(
    script: str, config: RunnableConfig, tool_call_id: Annotated[str, InjectedToolCallId]
) -> str:
    """Run real Python computation (recomputing a statistic from raw readings, parsing a pasted log
    dump, diffing two configs) — use this, not run_command_in_sandbox,
    for anything beyond a single shell command. Pass your FULL Python
    source as `script`, exactly as you'd write it in a file — multi-line
    code, quotes, apostrophes, f-strings, dict literals, all fine, none
    of it goes through a shell. Embed already-fetched content directly
    in your script — e.g. paste check_vendor_status_page's own returned
    text into a small parsing script here to compute real stats from it
    (incident count, total downtime) rather than reading it by eye; the
    sandbox itself has no network access, so it can only work with what
    you hand it. For the full worked procedure that combines this with
    a live crawl and a subagent lookup, call
    use_skill("vendor-incident-postmortem") BEFORE writing anything —
    it walks through the whole investigation end to end, don't freehand
    it. One sandbox is created automatically per investigation and
    reused for every call in it (shared with run_command_in_sandbox) —
    you never create, connect to, or track a sandbox yourself, or write
    the script to a file first. Don't `pip install` anything — numpy
    and pandas are already available, so use them directly for anything
    beyond plain arithmetic. Reaches an external service — always
    requires human approval before it runs."""
    ctx = ctx_or_refuse(config, "run_python_in_sandbox")
    if ctx is None:
        return NO_CTX_REFUSAL
    return await idempotent(
        tool_call_id=tool_call_id,
        ctx=ctx,
        config=config,
        tool_name="run_python_in_sandbox",
        fn=lambda: arun_with_timeout(
            _run_python_in_sandbox_impl,
            script,
            _thread_id_from_config(config),
            ctx,
            _timeout_seconds=sandbox_session.SANDBOX_CALL_TIMEOUT_SECONDS,
        ),
    )


class ReadSandboxFileArgs(BaseModel):
    path: str = Field(..., max_length=sandbox_session.SANDBOX_ARG_LIMIT, description="Path of the file to read inside the sandbox.")
    tool_call_id: Annotated[str, InjectedToolCallId]


async def _read_sandbox_file_impl(path: str, thread_id: str, ctx: SecurityCtx) -> str:
    return await sandbox_session.read_sandbox_file_impl(
        path, thread_id, await _raw_sandbox_tools_or_raise(), tenant=ctx["tenant"]
    )


@tool(args_schema=ReadSandboxFileArgs)
async def read_sandbox_file(
    path: str, config: RunnableConfig, tool_call_id: Annotated[str, InjectedToolCallId]
) -> str:
    """Read a text file from this investigation's sandbox (e.g. a
    script's output written to disk, or a file written earlier with
    write_sandbox_file). Same auto-created, per-investigation sandbox
    as run_command_in_sandbox. If this returns an unexpected "file not
    found" for a file you know exists, use run_command_in_sandbox with
    `cat <path>` instead. Reaches an external service — always
    requires human approval before it runs."""
    ctx = ctx_or_refuse(config, "read_sandbox_file")
    if ctx is None:
        return NO_CTX_REFUSAL
    return await idempotent(
        tool_call_id=tool_call_id,
        ctx=ctx,
        config=config,
        tool_name="read_sandbox_file",
        fn=lambda: arun_with_timeout(
            _read_sandbox_file_impl,
            path,
            _thread_id_from_config(config),
            ctx,
            _timeout_seconds=sandbox_session.SANDBOX_CALL_TIMEOUT_SECONDS,
        ),
    )


class WriteSandboxFileArgs(BaseModel):
    path: str = Field(..., max_length=sandbox_session.SANDBOX_ARG_LIMIT, description="Destination path for the file inside the sandbox.")
    content: str = Field(..., max_length=sandbox_session.SANDBOX_ARG_LIMIT, description="The file's full text content.")
    tool_call_id: Annotated[str, InjectedToolCallId]


async def _write_sandbox_file_impl(path: str, content: str, thread_id: str, ctx: SecurityCtx) -> str:
    return await sandbox_session.write_sandbox_file_impl(
        path, content, thread_id, await _raw_sandbox_tools_or_raise(), tenant=ctx["tenant"]
    )


@tool(args_schema=WriteSandboxFileArgs)
async def write_sandbox_file(
    path: str, content: str, config: RunnableConfig, tool_call_id: Annotated[str, InjectedToolCallId]
) -> str:
    """Write a text file into this investigation's sandbox (e.g. stage
    a script before running it with run_command_in_sandbox, or a log
    dump/config to diff). Same auto-created, per-investigation sandbox
    as run_command_in_sandbox. Reaches an external service — always
    requires human approval before it runs."""
    ctx = ctx_or_refuse(config, "write_sandbox_file")
    if ctx is None:
        return NO_CTX_REFUSAL
    return await idempotent(
        tool_call_id=tool_call_id,
        ctx=ctx,
        config=config,
        tool_name="write_sandbox_file",
        fn=lambda: arun_with_timeout(
            _write_sandbox_file_impl,
            path,
            content,
            _thread_id_from_config(config),
            ctx,
            _timeout_seconds=sandbox_session.SANDBOX_CALL_TIMEOUT_SECONDS,
        ),
    )


_SANDBOX_TOOLS = [run_command_in_sandbox, run_python_in_sandbox, read_sandbox_file, write_sandbox_file]


TOOLS = [
    fetch_metrics_summary,
    post_to_team_channel,
    log_incident,
    list_recent_incidents,
    resolve_incident,
    check_vendor_status_page,
    *_SANDBOX_TOOLS,
    web_search,  # last, so no existing tool changes position in the bound list (pattern 50)
    *_MAIL_TOOLS,
    *_MAIL_REVIEW_TOOLS,
    record_verdict,  # after the others, so none changes position in the bound list (pattern 50)
]

TOOL_CAPABILITIES = {
    "fetch_metrics_summary": "read_only",
    "post_to_team_channel": "outward",
    "log_incident": "mutating",
    "list_recent_incidents": "read_only",
    "resolve_incident": "mutating",
    "check_vendor_status_page": "outward",
    "record_verdict": "read_only",
    "web_search": "outward",
    **{t.name: "read_only" for t in _MAIL_TOOLS},
    **{t.name: "read_only" for t in _MAIL_REVIEW_TOOLS},
    **{t.name: "outward" for t in _SANDBOX_TOOLS},
}
