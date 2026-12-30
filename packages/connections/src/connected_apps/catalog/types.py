"""What an app and its tools are described with (specs/038 data-model.md, "Defined in code: the catalog").

The catalog is data in code, not a table: a tool's arguments are a pydantic model the agent's tool schema is built from, and its approval
sentence is a function. `catalog/checks.py` holds every entry to the rules the constitution asks of a tool (Principle III: fixed, typed,
bounded), and a test runs those rules over the real catalog as well as over broken examples.
"""
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal

from pydantic import BaseModel

from connected_apps.settings import Provider

Tier = Literal["read_only", "mutating", "outward"]
Scope = Literal["personal", "team"]
Idempotency = Literal["target_key", "natural", "first_layer_only"]

# The catalog's filter chips, in the order the Apps page shows them.
CATEGORIES: tuple[str, ...] = ("Communication", "Productivity", "Content & Files", "Social")


@dataclass(frozen=True)
class OAuth2Method:
    provider: Provider  # one token endpoint and one revoke endpoint per provider
    scopes: tuple[str, ...]  # what THIS app asks for; the Google apps share a client, not a scope list
    extra_authorize_params: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    user_scopes: bool = False  # Slack: a user token (acts as the person) instead of a bot token


@dataclass(frozen=True)
class SecretMethod:
    field_label: str  # "Bot token"
    help: str  # where to get one, shown in the connect dialog


@dataclass(frozen=True)
class Source:
    """Another app a tool reads files from, on its way to its own: through the account a read of that app would use now."""

    app: str
    needs_scopes: frozenset[str]


@dataclass(frozen=True)
class ToolDefinition:
    tool_id: str  # GMAIL_SEND_EMAIL: ^[A-Z][A-Z0-9_]{2,63}$, starting with its app's tool_prefix
    title: str  # "Send an email"
    description: str  # read by a person on the Apps page AND by the model; reviewed like a prompt
    tier: Tier
    args: type[BaseModel]  # bounded strings, closed enums, no free-form mapping
    needs_scopes: frozenset[str] = frozenset()  # a connection that was not granted these gets `missing_scope`
    # (raw args, the account's display name) -> the approval card's sentence. Every write has one.
    describe: Callable[[Mapping[str, object], str], str] | None = None
    # How a write is kept from reaching the provider twice (research.md R8). Every write has one.
    idempotency: Idempotency | None = None
    # raw args -> what the call carries, as (label, value) rows a card lays out (To, Subject, Message). A client with a card shows these INSTEAD of
    # the sentence, so they must say everything the person is approving.
    rows: Callable[[Mapping[str, object]], tuple[tuple[str, str], ...]] | None = None
    source: Source | None = None
    timeout_seconds: float | None = None  # how long the host waits for the whole call, when its usual limit is too short (files to carry)


@dataclass(frozen=True)
class AppDefinition:
    id: str  # gmail, googledrive, ...: what CONNECTED_APPS_ENABLED lists
    name: str
    category: str  # one of CATEGORIES
    description: str
    logo: str  # a file name under connected_apps/assets/logos/
    tool_prefix: str  # GMAIL_: every one of its Tool IDs starts with it
    method: OAuth2Method | SecretMethod
    scopes_allowed: frozenset[Scope]  # slackbot: {"team"}; slack and x: {"personal"}; the rest: both
    tools: tuple[ToolDefinition, ...]
