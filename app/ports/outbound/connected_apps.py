"""Connected apps (specs/038 US3): the tools of the apps a person or their team connected, as the agent sees them.

Plain types, no import of `connected_apps` (research.md R2): the adapter (`app/connections_integration/adapter.py`) turns the package's catalog,
account choice and calls into these. Which account a call uses is chosen by code (`account_for`), never by the model: `AccountRef` is in no tool's
arguments. A write's account is chosen when the call pauses for approval and recorded with it; `run` acts on it or refuses `account_changed` when it
is no longer in use, so an approval never runs on an account nobody saw.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel

from app.core.security import SecurityCtx
from app.ports.slot import Slot

Tier = Literal["read_only", "mutating", "outward"]
RefusalKind = Literal["not_connected", "needs_reconnect", "missing_scope", "account_changed", "provider_unavailable", "provider_refused"]

# The reserved argument the approval gate adds to a connected-app write's call when it builds the card, so the card, the approval id and the
# recorded pause all carry the account the person saw. Never in an args model (the model cannot set it) and dropped before the tool runs.
ACCOUNT_ARG = "__connected_account__"
# Where `graph_node_tools` hands a tool the accounts recorded at the pause, keyed by tool call id (`State.app_accounts`).
APP_ACCOUNTS_KEY = "connected_app_accounts"
# The tool's metadata key that marks a connected-app tool, with its app id as the value.
METADATA_KEY = "connected_app"
# What a card says for a write that has no account recorded. Such a write is no longer offered (TOOL_PATTERNS.md 215), so only a pause from before that shows it:
# approving it runs nothing (the tool refuses).
NO_ACCOUNT = "none connected"


@dataclass(frozen=True)
class ToolSpec:
    tool_id: str  # GMAIL_SEND_EMAIL
    name: str  # tool_id.lower(): what the model calls
    app: str
    app_name: str
    title: str
    description: str
    tier: Tier
    args_model: type[BaseModel]
    describe: Callable[[Mapping[str, object], str], str] | None  # (args, account display name) -> the card's sentence; every write has one
    rows: Callable[[Mapping[str, object]], tuple[tuple[str, str], ...]] | None = None  # args -> what the call carries, as the card's labelled rows
    timeout_seconds: float | None = None  # how long to wait for the whole call; None: the usual limit of a tool
    subject: Callable[[Mapping[str, object]], str] | None = None  # args -> the app and what this call is about, for the row a person watches it on
    summarize: Callable[[str], str | None] | None = None  # the call's text (not a refusal, not framed) -> what came back, in one line


@dataclass(frozen=True)
class AccountRef:
    connection_id: str
    app: str
    scope: Literal["personal", "team"]
    owner: str | None
    display_name: str

    def as_record(self) -> dict[str, str | None]:
        """What the pause keeps in State: plain JSON, so the checkpoint serializer needs no new type."""
        return {"connection_id": self.connection_id, "app": self.app, "scope": self.scope, "owner": self.owner, "display_name": self.display_name}

    @classmethod
    def from_record(cls, record: Mapping[str, object]) -> AccountRef:
        scope = record["scope"]
        if scope not in ("personal", "team"):
            raise ValueError(f"not an account scope: {scope!r}")
        owner = record.get("owner")
        return cls(connection_id=str(record["connection_id"]), app=str(record["app"]), scope=scope,
                   owner=str(owner) if owner is not None else None, display_name=str(record["display_name"]))


@dataclass(frozen=True)
class Refusal:
    kind: RefusalKind
    app: str
    app_name: str
    message: str  # for the model and the person; never a provider's body

    def as_result(self) -> dict[str, dict[str, str]]:
        """The tool result a client recognizes (contracts/http-api.md): `not_connected` and `needs_reconnect` become a connect card."""
        return {"connected_apps_refusal": {"kind": self.kind, "app": self.app, "app_name": self.app_name, "message": self.message}}


class ConnectedApps(Protocol):
    def tool_specs(self, apps: Sequence[str]) -> list[ToolSpec]:
        """The tools of these apps that the deployment has configured, in catalog order. An app not configured has none."""
        ...

    async def account_for(self, ctx: SecurityCtx, app: str) -> AccountRef | Refusal:
        """The account a call of this person's would use now: their own in use, else the team's in use, else a refusal."""
        ...

    async def run(self, ctx: SecurityCtx, tool_id: str, args: BaseModel, *, account: AccountRef, call_id: str) -> str | Refusal:
        """One call through `account`. The text is scrubbed, bounded and framed as untrusted data. `call_id` is the tool call's id, the same when the call is
        delivered again: a write marks its target with it (constitution Principle IV). Raises `TimeoutError` when a write's answer was lost: it may have
        run, and a refusal would say it did not."""
        ...


connected_apps: Slot[ConnectedApps] = Slot("connected_apps", ConnectedApps)
