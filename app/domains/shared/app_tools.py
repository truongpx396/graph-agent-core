"""Connected-app tools (specs/038 US3): each catalog tool of the apps a domain names becomes an agent tool that acts through the account code
chose, never one the model named.

A read chooses the account when it runs. A write was given its account when it paused for approval (`agent` records it in
`State.app_accounts`, the card shows it, and the approval id covers it), and runs only on that one: `run` refuses `account_changed` when it is
no longer in use, and a write nobody was shown an account for is refused the same way. A write is exactly-once (`idempotent`) and a timeout is
surfaced as a write that may have run (`MutatingToolTimedOutError`). The tier is the catalog's and nothing here can lower it: no connected-app tool is
auto-approvable (`build_graph` refuses one in `auto_approvable`).
"""
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Annotated, Any

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, InjectedToolCallId, StructuredTool
from pydantic import create_model

from app.core.security import Policy, valid_ctx
from app.core.tool_idempotency import idempotent
from app.core.tool_runtime import NO_CTX_REFUSAL, arun_with_timeout, ctx_from_config
from app.core.untrusted import unframed
from app.ports.outbound.connected_apps import (
    ACCOUNT_ARG,
    APP_ACCOUNTS_KEY,
    METADATA_KEY,
    NO_ACCOUNT,
    AccountRef,
    Refusal,
    ToolSpec,
    connected_apps,
)
from app.ports.outbound.domains import ConnectPrompt, Effect, ToolDisplay

_UNSEEN = "The {app} account changed after this was approved, so nothing was done. Ask again to use the account now chosen."


@dataclass(frozen=True)
class AppTools:
    tools: list[BaseTool]
    capabilities: dict[str, str]
    display: dict[str, ToolDisplay]


def app_tools(apps: Sequence[str], policy: Policy) -> AppTools:
    """The tools of these apps that the deployment configured. Read at the domain's `tools()`, after `wire()`. `policy` is the domain's: it
    must list each tool's name (`tool_id.lower()`), as it lists the domain's own tools."""
    specs = connected_apps.get().tool_specs(apps) if apps else []
    return AppTools(
        tools=[_tool(spec, policy) for spec in specs],
        capabilities={spec.name: spec.tier for spec in specs},
        display={spec.name: _display(spec) for spec in specs},
    )


def _text(result: str | Refusal) -> str:
    return json.dumps(result.as_result()) if isinstance(result, Refusal) else result


def _tool(spec: ToolSpec, policy: Policy) -> BaseTool:
    # The catalog's arguments plus the call id, injected by the tool node and never shown to the model.
    schema = create_model(f"{spec.args_model.__name__}Call", __base__=spec.args_model, tool_call_id=(Annotated[str, InjectedToolCallId], ...))

    async def run(config: RunnableConfig, tool_call_id: str, **fields: Any) -> str:
        ctx = ctx_from_config(config)
        if not valid_ctx(ctx) or not policy.permit(spec.name, ctx):
            return NO_CTX_REFUSAL
        args = spec.args_model.model_validate(fields)
        port = connected_apps.get()
        if spec.tier == "read_only":
            account = await port.account_for(ctx, spec.app)
            if isinstance(account, Refusal):
                return _text(account)
            return _text(await arun_with_timeout(port.run, ctx, spec.tool_id, args, account=account, call_id=tool_call_id, _timeout_seconds=spec.timeout_seconds))
        recorded = ((config.get("configurable") or {}).get(APP_ACCOUNTS_KEY) or {}).get(tool_call_id)
        if recorded is None:
            now = await port.account_for(ctx, spec.app)
            if isinstance(now, Refusal):
                return _text(now)
            return _text(Refusal("account_changed", spec.app, spec.app_name, _UNSEEN.format(app=spec.app_name)))
        account = AccountRef.from_record(recorded)

        async def call() -> str:
            return _text(await arun_with_timeout(port.run, ctx, spec.tool_id, args, account=account, call_id=tool_call_id, _timeout_seconds=spec.timeout_seconds))

        return await idempotent(tool_call_id=tool_call_id, ctx=ctx, config=config, tool_name=spec.name, fn=call)

    return StructuredTool.from_function(
        coroutine=run, name=spec.name, description=spec.description, args_schema=schema, metadata={METADATA_KEY: spec.app}
    )


def _display(spec: ToolSpec) -> ToolDisplay:
    def describe(args: Mapping[str, Any]) -> Effect:
        account = str(args.get(ACCOUNT_ARG) or NO_ACCOUNT)
        plain = {key: value for key, value in args.items() if key != ACCOUNT_ARG}
        text = spec.describe(plain, account) if spec.describe else spec.title
        # A card with rows shows no sentence, so an app that lays out none has its sentence as one: "Account" alone would ask a person to approve they know not what.
        rows = spec.rows(plain) if spec.rows else (("Action", text),)
        return Effect(text, target=f"{spec.app_name} ({account})", fields=(("Account", account), *rows))

    def summarize(result: str) -> str | None:
        """A call that did not run (no permission, the provider did not answer) says so: its step is not an error, so it looked like one that worked."""
        if refusal := _refusal(result):
            return str(refusal.get("message") or "") or None
        answer = unframed(result)  # what the app answered is always framed; anything else is not the catalog's to read
        return spec.summarize(answer) if spec.summarize and answer else None

    return ToolDisplay(spec.title, describe=describe if spec.tier != "read_only" else None, summarize=summarize, subject=spec.subject, connect=connect_prompt)


def _refusal(result: str) -> dict[str, Any] | None:
    if not result.startswith('{"connected_apps_refusal"'):
        return None
    try:
        refusal = json.loads(result)["connected_apps_refusal"]
    except (ValueError, KeyError, TypeError):
        return None
    return refusal if isinstance(refusal, dict) else None


def connect_prompt(result: str) -> ConnectPrompt | None:
    """The refusal object of a call that needs the person to connect (or reconnect) the app, else None (any other result or refusal)."""
    refusal = _refusal(result)
    if refusal is None or refusal.get("kind") not in ("not_connected", "needs_reconnect"):
        return None
    return ConnectPrompt(kind=refusal["kind"], app=str(refusal["app"]), app_name=str(refusal["app_name"]), message=str(refusal["message"]))


def is_connected_app_tool(tool: BaseTool) -> bool:
    return bool((tool.metadata or {}).get(METADATA_KEY))

