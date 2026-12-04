"""The Connectors page's rules: where a tenant's critical notices go (specs/029; docs/CHANNEL_PATTERNS.md 137).

A domain agent that escalates a ticket, hands a lead off or logs an incident tells the team channel (`app/ports/outbound/notify.py`). A tenant that sets up a connector
gets the same text in its own Slack channel. What this module decides, and the store and the sender do not:

- **Who may change one.** This app has no role model, so by default every signed-in person of the tenant may (it is the tenant's setting, not a person's). `CONNECTORS_ADMINS`
  narrows that to named principals; everyone else may read the list and is refused a change (`NotAllowedError`). Reading never shows the credential.
- **What a Slack URL must look like.** Only `https://hooks.slack.com/...`. The server makes the request, so a URL of the caller's choosing would be a way to make this
  deployment call an address on its own network (SSRF); an allow-listed host is the fix, not a deny-list of private ranges.
- **Which tenant.** Always the ctx's, stamped at the door; an id from another tenant is simply "not found".
- **How many.** `MAX_CONNECTORS_PER_TENANT`, so a page cannot grow a table or fan one notice out to hundreds of webhooks.

A connector is NOT a way to approve anything: it only carries notices out. Approving from Slack is a separate change (it needs the Slack user tied to a person, Principle II).
"""
import logging
import re
import secrets
from dataclasses import dataclass

from app.core.config import CONNECTORS_ADMINS, MAX_CONNECTORS_PER_TENANT
from app.core.security import SecurityCtx, valid_ctx
from app.ports.outbound import domains
from app.ports.outbound.connectors import Connector, connector_sink, connector_store

logger = logging.getLogger(__name__)

KINDS = ("slack",)
NAME_MAX_CHARS = 60
# Slack's own shapes: an app's incoming webhook, and a workflow's. Nothing else is Slack's.
_SLACK_URL = re.compile(r"^https://hooks\.slack\.com/(?:services|workflows|triggers)/[A-Za-z0-9_/-]{8,200}$")
TEST_MESSAGE = "✅ Graph Agent Core can reach this channel. Critical notices from your agents will appear here."


class ConnectorError(Exception):
    """A request the rules refuse. The message is safe to show the caller."""


class NotAllowedError(ConnectorError):
    pass


class NotFoundError(ConnectorError):
    pass


class InvalidError(ConnectorError):
    pass


class LimitReachedError(ConnectorError):
    pass


@dataclass(frozen=True)
class ConnectorList:
    connectors: list[Connector]
    can_edit: bool


def can_edit(ctx: SecurityCtx) -> bool:
    return valid_ctx(ctx) and (not CONNECTORS_ADMINS or ctx["principal"] in CONNECTORS_ADMINS)


def _require_valid(ctx: SecurityCtx) -> None:
    if not valid_ctx(ctx):
        raise NotAllowedError("no valid identity")


def _require_editor(ctx: SecurityCtx) -> None:
    _require_valid(ctx)
    if not can_edit(ctx):
        raise NotAllowedError("changing connectors is limited to this deployment's connector admins")


def _clean_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not cleaned or len(cleaned) > NAME_MAX_CHARS:
        raise InvalidError(f"the name must be 1 to {NAME_MAX_CHARS} characters")
    return cleaned


def _clean_webhook(kind: str, url: str) -> str:
    if kind != "slack":
        raise InvalidError(f"unknown connector kind {kind!r}: one of {', '.join(KINDS)}")
    cleaned = url.strip()
    if not _SLACK_URL.fullmatch(cleaned):
        raise InvalidError("that is not a Slack incoming-webhook URL (https://hooks.slack.com/services/...)")
    return cleaned


def _clean_domains(names: list[str]) -> list[str]:
    known = set(domains.domain_catalog.get().names())
    unknown = sorted(set(names) - known)
    if unknown:
        raise InvalidError(f"unknown domain(s): {', '.join(unknown)}")
    return sorted(set(names))


async def list_connectors(ctx: SecurityCtx) -> ConnectorList:
    _require_valid(ctx)
    return ConnectorList(await connector_store.get().for_tenant(ctx["tenant"]), can_edit(ctx))


async def create_connector(ctx: SecurityCtx, *, kind: str, name: str, webhook_url: str, domain_names: list[str], enabled: bool) -> Connector:
    _require_editor(ctx)
    clean = (_clean_name(name), _clean_webhook(kind, webhook_url), _clean_domains(domain_names))
    # Read-then-insert: two simultaneous creates can pass by one. The cap is a guard against a runaway page, not an exact quota.
    if len(await connector_store.get().for_tenant(ctx["tenant"])) >= MAX_CONNECTORS_PER_TENANT:
        raise LimitReachedError(f"a tenant may have at most {MAX_CONNECTORS_PER_TENANT} connectors")
    created = await connector_store.get().create(
        tenant=ctx["tenant"], connector_id=secrets.token_hex(8), kind=kind, name=clean[0], secret=clean[1], domains=clean[2], enabled=enabled, principal=ctx["principal"]
    )
    logger.info("connector_created", extra={"connector_id": created.id, "connector_kind": kind})
    return created


async def update_connector(
    ctx: SecurityCtx, connector_id: str, *, name: str, webhook_url: str | None, domain_names: list[str], enabled: bool
) -> Connector:
    _require_editor(ctx)
    current = next((c for c in await connector_store.get().for_tenant(ctx["tenant"]) if c.id == connector_id), None)
    if current is None:
        raise NotFoundError("no such connector")
    # An omitted URL keeps the stored one: the page never has it to send back.
    secret = None if webhook_url is None else _clean_webhook(current.kind, webhook_url)
    updated = await connector_store.get().update(
        tenant=ctx["tenant"], connector_id=connector_id, name=_clean_name(name), secret=secret, domains=_clean_domains(domain_names), enabled=enabled, principal=ctx["principal"]
    )
    if updated is None:  # deleted between the read and the write
        raise NotFoundError("no such connector")
    logger.info("connector_updated", extra={"connector_id": connector_id, "connector_kind": current.kind, "url_replaced": secret is not None})
    return updated


async def delete_connector(ctx: SecurityCtx, connector_id: str) -> None:
    _require_editor(ctx)
    if not await connector_store.get().delete(ctx["tenant"], connector_id):
        raise NotFoundError("no such connector")
    logger.info("connector_deleted", extra={"connector_id": connector_id})


async def send_test(ctx: SecurityCtx, connector_id: str) -> None:
    """Sends one message through one connector and raises what the sender raised, so the page can say why it did not arrive. Allowed to anyone who may change connectors:
    it makes this server call out, and a viewer has no use for it."""
    _require_editor(ctx)
    target = await connector_store.get().secret(ctx["tenant"], connector_id)
    if target is None:
        raise NotFoundError("no such connector")
    await connector_sink.get().deliver(target.kind, target.secret, TEST_MESSAGE)
