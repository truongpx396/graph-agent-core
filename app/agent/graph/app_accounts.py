"""Which connected account each connected-app write will use, decided when the model asks for it (specs/038 US3, T058).

`agent` records it in `State.app_accounts` beside the calls; `human_approval` shows it (the reserved `ACCOUNT_ARG`, so the card and the approval id
both carry it); `tools` hands it to the tool, which runs on that account or refuses. Recorded once, like `auto_approved_calls` (pattern 134): the
gate runs again on a resume and must read the same answer, not a fresh choice the person never saw.

A write with no account to use, or with arguments its tool does not take, cannot run, whatever a person answers, so it is not offered for approval: its
refusal is recorded instead (`State.app_refusals`), and `tool_batch_guard` answers the call with it (TOOL_PATTERNS.md 215). That only ever removes a
call; it approves none.
"""
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, TypedDict, cast

from langchain_core.messages import ToolCall
from langchain_core.tools import BaseTool
from pydantic import BaseModel, ValidationError

from app.agent.graph.loop_guards import tool_capability
from app.core.security import SecurityCtx, valid_ctx
from app.ports.outbound.connected_apps import (
    ACCOUNT_ARG,
    METADATA_KEY,
    NO_ACCOUNT,
    AccountRef,
    connected_apps,
)

AccountRecords = dict[str, dict[str, str | None]]


class AccountChoice(TypedDict):
    """The State keys `agent` writes beside its calls. Both every time, so nothing of an earlier reply is left."""

    app_accounts: AccountRecords
    app_refusals: dict[str, str]  # call id -> the refusal, in the words the tool itself would answer with


Resolver = Callable[[SecurityCtx | None, Sequence[ToolCall]], Awaitable[AccountChoice]]


def connected_writes(tools: Sequence[BaseTool], capabilities: Mapping[str, str]) -> dict[str, str]:
    """Tool name -> app id, for each connected-app tool that is not `read_only`."""
    found: dict[str, str] = {}
    for tool in tools:
        app = (tool.metadata or {}).get(METADATA_KEY)
        if app and tool_capability(tool.name, capabilities) != "read_only":
            found[tool.name] = str(app)
    return found


def _arguments_problem(tool: BaseTool, call: ToolCall) -> str | None:
    """What the tool's own check would say after the approval, without repeating the value."""
    try:
        cast(type[BaseModel], tool.args_schema).model_validate({**call["args"], "tool_call_id": call["id"]})
    except ValidationError as error:
        wrong = "; ".join(f"{'.'.join(str(part) for part in one['loc']) or 'arguments'}: {one['msg'].removeprefix('Value error, ')}" for one in error.errors())
        return f"This call did not run, and the person was not asked about it, because its arguments are not valid. {wrong}. Correct them and call it again."
    return None


def make_resolver(writes: Mapping[str, str], tools: Sequence[BaseTool]) -> Resolver:
    by_name = {tool.name: tool for tool in tools}

    async def resolve(ctx: SecurityCtx | None, calls: Sequence[ToolCall]) -> AccountChoice:
        if not valid_ctx(ctx):
            return {"app_accounts": {}, "app_refusals": {}}  # the tool refuses without a ctx anyway
        records: AccountRecords = {}
        refusals: dict[str, str] = {}
        for call in calls:
            app = writes.get(call["name"])
            if app is None or not call.get("id"):
                continue
            account = await connected_apps.get().account_for(ctx, app)
            if not isinstance(account, AccountRef):
                refusals[str(call["id"])] = json.dumps(account.as_result())
            elif problem := _arguments_problem(by_name[call["name"]], call):
                refusals[str(call["id"])] = problem
            else:
                records[str(call["id"])] = account.as_record()
        return {"app_accounts": records, "app_refusals": refusals}

    return resolve


def approvable_by(calls: Sequence[ToolCall], records: Mapping[str, Mapping[str, Any]]) -> dict[str, Any] | None:
    """Whose answer a pause on these calls needs (specs/038 US7), or None when any approver's will do: the owner of the personal account a call
    would act through. All the calls of a pause are decided together, so one such call is enough. `principal` is None if two people's accounts
    ever met in one pause, which the account choice cannot produce: nobody can answer that one, and stopping it still works."""
    personal = [record for call in calls if (record := records.get(str(call.get("id")))) and record["scope"] == "personal"]
    if not personal:
        return None
    owners = {record["owner"] for record in personal}
    return {"principal": owners.pop() if len(owners) == 1 else None, "accounts": sorted({str(record["display_name"]) for record in personal})}


def _account_words(record: Mapping[str, Any]) -> str:
    """Whose account it is, not only which: an approver has to see that an email leaves from the team's mailbox and not from the asker's."""
    return f"the team's account {record['display_name']}" if record["scope"] == "team" else str(record["display_name"])


def shown_calls(calls: Sequence[ToolCall], writes: Mapping[str, str], records: Mapping[str, Mapping[str, Any]]) -> list[ToolCall]:
    """The calls as the card shows them: each connected-app write with the account it will use under `ACCOUNT_ARG`. Copies: the message's own
    calls are untouched, so the tool never receives the reserved argument."""
    shown: list[ToolCall] = []
    for call in calls:
        if call["name"] in writes:
            record = records.get(str(call.get("id")))
            name = _account_words(record) if record else NO_ACCOUNT
            call = ToolCall(name=call["name"], args={**call["args"], ACCOUNT_ARG: name}, id=call.get("id"), type="tool_call")
        shown.append(call)
    return shown
