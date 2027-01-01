"""What the OpenAPI document says about the API as a whole: its name, version, description and the groups its routes fall under.

A route describes itself (its models, its docstring); this is the part no single route can say. The document is committed as
`openapi.json` and a test fails while it is stale (`make openapi` rewrites it). Its `servers` list is added by that export and is
deliberately NOT set on the app: Swagger UI at `/docs` calls whatever `servers` names, so a fixed list would send "Try it out" from a page
served behind the front door to a different origin. Served live, the document names no server and a client uses the one it reached.
"""
from typing import Any

from fastapi import FastAPI

API_TITLE = "Graph Agent Core API"

# The CONTRACT's version, not a release number: nothing else in the repository is versioned. Raise it with every change to the contract
# (`make openapi-version` fails one that did not) and its major with a break (`make openapi-breaking` fails a break that did not); which
# step is the author's call. CI's `openapi` job runs both on every pull request.
API_VERSION = "4.42.0"
# 2.0.0: the document was corrected (it said the four streaming routes returned application/json).
# 2.1.0: the transcript can be read a page at a time (`limit`, `before`, and an `index` on each message).
# 3.0.0: a chat request is bounded: `message` (32,000 characters), `thread_id` (1 to 200, on chat, resume and cancel), `images` (4, each 7,000,000 characters).
# 3.1.0: a document can be deleted (`DELETE /ingest/documents`).
# 3.2.0: a person can delete one of their own sessions (`DELETE /chat/sessions/{thread_id}`; 204, 404, or 409 `thread_busy`).
# 3.3.0: a chat stream can be read again (`GET /chat/stream/{request_id}` with `Last-Event-ID`); its frames carry an `id:` and the response an `X-Request-Id`.
# 3.4.0: an answer can be rated (`POST /chat/feedback`: thumbs up or down, an optional comment).
# 3.5.0: a citation can say where to read its original document (`source_url`, optional).
# 4.0.0: three event types join the chat stream (`status`; `system_note`, sent before but never listed; `usage`, listed and not sent yet) and an error code,
#        `approval_superseded` (not sent yet). Each is a break to a client that rejects an unknown value, so all are declared at once (specs/025).
# 4.1.0: tool events carry `call_id`, `label`, `tier`, `at`, `outcome`, `kind`, `duration_ms`, `summary`; an approval carries `approval_id` and `items`
#        (also on `pending_approval`), and a resume may name the `approval_id` it answers. `usage` is sent, and envelopes carry `details.kind`.
# 4.2.0: `tool_start` can say what the call is about (`subject`, optional).
# 4.3.0: `GET /v1/runtime`, `GET /chat/approvals`, `?domain=*` on the session list, and `read_only` on a chat request.
# 4.4.0: a subagent's tool events carry `parent_call_id`, the delegating call (optional).
# 4.5.0: an answer has a `message_id` (on `done` and in the transcript, with the person's `rating`), and `POST /chat/feedback` takes it.
# 4.6.0: a person can summarize a conversation's earlier turns now (`POST /chat/compact`).
# 4.7.0: `autonomous` on a chat request, `auto_approve` on a runtime tool, and `auto_approved` on `tool_start` (all optional).
# 4.8.0: what a conversation takes of the context window, by part (`GET /chat/sessions/{thread_id}/context`).
# 4.9.0: that route also says what the conversation has used (`conversation_usage`, optional).
# 4.10.0: how much of a turn's input the provider's prompt cache served (`usage.cached_input_tokens`), and, on that route, the latest call's share and time (`last_model_call`, optional).
# 4.11.0: a tenant can set up where its critical notices go (`/v1/connectors`: list, create, change, delete and test a Slack connector).
# 4.12.0: a team can share a conversation by role (specs/031): `GET /chat/sessions` and `GET /chat/approvals` take `shared=true`; a session says `shared`, `can_send`
#         and `can_approve`, a waiting approval says `shared`, and a message says who wrote it (`author`). All optional, and nothing changes until an operator names a domain.
# 4.13.0: a deployment's own pipeline can start an agent turn with no person asking (`POST /v1/system-runs`, specs/032): a service account names a skill, a reference and labels, and
#         the team answers what the run pauses on. A new route; nothing changes until an operator names the roles and domains.
# 4.14.0: the team's notices (`GET /v1/notices`, specs/034 Part 4): what the team channel told the tenant, critical first. A session says `system_run`, `labels` and
#         `waiting`. A new route and optional fields.
# 4.15.0: a session says why its last turn `stopped` before it finished, and a system run's opening message is a `system` line with `origin` (specs/034 Part 5).
# 4.16.0: `GET /chat/sessions/{thread_id}/live` names the turn running in a conversation, so someone else who may read it can watch it, and
# `.../steps` says how far its playbook has got (specs/034 Part 6).
#         Optional fields.
# 4.17.0: an answer in the transcript carries its `trail`: the steps it showed, how long it worked and its usage (optional).
# 4.18.0: a page can be told when a turn starts or ends in a conversation it may read (`GET /chat/events`, a stream of `hello`, `hint` and `bye`; 404 while the deployment has it off).
# 4.19.0: `POST /ingest/upload` and `DELETE /ingest/documents` answer 403 to a person who holds none of the roles in `KNOWLEDGE_EDITOR_ROLES` (identity mode only).
# 4.19.1: `bye` documents its third reason, `unavailable` (the stream's broker could not be reached); it was sent from 4.18.0 and absent from the contract.
# 4.20.0: a system run's opening message carries `start` (its playbook, item and labels as parts), beside the sentence in `text` (optional).
# 4.21.0: an agent on the runtime card says its `audience` (`staff` or `public`), and the card lists only the agents the caller may open; `support-public` is the first `public` one. A domain a
#         caller may not open (`STAFF_ROLES`) answers 422 as an unknown one does. `POST /ingest/upload` takes an optional `domains` field (the documents' domain tags). `/usage` and
#         `/v1/connectors` answer 403 to a person who is not staff.
# 4.22.0: a paused turn says what it did before it paused (`GET /chat/sessions/{thread_id}/pending_approval` carries `trail`), and a system run's `start` names the mail it is about
#         (`mail`: subject, sender, `received_at`) to a person who may read the team's mail. An approval item can carry `fields`, the call's free text (a message, a reason)
#         as labelled rows beside the one-line `effect`. All optional.
# 4.23.0: a playbook's progress says more than a tick: each step's tools carry their own `state` and `count`, a step lists the `calls` that ran for it (what each was
#         about and found), and a step that applies only sometimes carries its `when` (specs/037).
# 4.24.0: a system run in `GET /chat/sessions` and in `GET /chat/approvals` carries `mail_subject`, the subject of the mail it is about, for a person who may work the
#         team's mail (optional; null otherwise).
# 4.25.0: a system run's `start` (`GET /chat/sessions/{thread_id}/messages`) carries `trace_id`, the Langfuse trace of its first model turn, and `trace_url` when the operator
#         set `LANGFUSE_PUBLIC_URL` (both optional).
# 4.26.0: `GET /v1/finance/holds/{invoice_id}/evidence` (staff): the evidence record of the holds on an invoice as a printable page, a CSV or text. A new route; nothing existing changes.
# 4.27.0: `GET /v1/finance/overview` (staff): the open holds and the step each waits at, the last payment run and what it left out, and the month so far's bank lines traced to the runs. A new route;
#         nothing existing changes.
# 4.28.0: connected apps, reading (specs/038 PR 2, staff): `GET /v1/apps` (the catalog, with tab and category counts), `GET /v1/apps/{app_id}` (an app's accounts and tools) and
#         `GET /v1/apps/{app_id}/logo` (public). New routes; nothing existing changes.
# 4.29.0: connecting an app (specs/038 PR 3): `POST /v1/apps/{app_id}/connections` (an OAuth app's sign-in page and the `ca_flow` cookie, or a secret app's
#         account) and `GET /v1/apps/oauth/callback` (public, always 303). An app's page says a secret app's `secret_label` and `secret_help`. Additive.
# 4.30.0: a connected-app call whose app must be connected first says so on `tool_end` (`connect`, optional; specs/038 PR 5).
# 4.31.0: a pause on a call that would act through somebody's personal account says whose answer it needs (`approvable_by`, on `approval_required` and on
#         `pending_approval`, optional), and `POST /chat/resume` answers 403 `approval_owner_only` to anyone else (specs/038 PR 6).
# 4.32.0: managing a connected account (specs/038 PR 8): `PATCH` and `DELETE /v1/apps/connections/{connection_id}` and `POST .../reconnect`. New routes.
# 4.36.0: `tool_end` can carry a `summary` on `error` too: why the call failed, when that is known (4.35.0 is another branch's). No new field.
# 4.39.0: knowledge pages (specs/039; 4.37.0 and 4.38.0 are other branches'): `/v1/knowledge/pages`, `/review`, `/facts/{fact_id}/decide`, `/documents` and `/export`, and
#         `page_id` on a citation whose source is one (optional). New routes; nothing existing changes.
# 4.40.0: `/v1/knowledge/documents/{document_id}/changes`, `/map`, `/drafts` and `/drafts/keep` (specs/039). New routes.
# 4.40.1: a deleted document's cached answers are not served again, and the deletion says so. No field changes.
# 4.41.0: `GET /v1/knowledge/documents/{document_id}`, the text of a document; `section` on a page's line and `fact_id` on its source (optional).
# 4.42.0: `GET /v1/knowledge/search` and `/pages/{page_id}/related`, and `mentions` on a page's line (optional). New routes.

API_DESCRIPTION = """\
A multi-tenant, multi-domain LangGraph RAG agent. A client starts a turn, reads its events as they stream, answers an approval the
agent asks for, and lists its own past sessions. One graph serves every domain; `X-Domain` picks which (default `ecorp`).

**Who is calling.** Behind the front door (the authlimit service) a client sends `Authorization: Bearer <access token>`; the door
verifies it and gives the API a signed identity, so the tenant and person are never taken from a header or a body. Only a deployment run
with `AUTH_MODE=headers` (a developer's machine, the tests) reads `X-Tenant-Id` and `X-Principal-Id` as sent. Everything a caller reads or
changes is scoped to its tenant and person.

**Errors.** A refusal the application makes is the canonical envelope `{"code", "message", "details"}`; switch on `code`, not on the
text. A turn's own failures arrive as an `error` event on its stream, in the same shape.

**Streams.** `POST /chat/stream/queued` and `GET /ingest/stream/{job_id}` answer with server-sent events, which OpenAPI describes only
as a `text/event-stream` body; the event vocabulary is in the first route's description.

**Compatibility.** Ignore an event `type`, an error `code` or a status value you do not know: a later version may add one.
"""

# Route-level `tags=` name these; the order here is the order the document lists them in.
TAGS: list[dict[str, Any]] = [
    {"name": "chat", "description": "Start a turn, answer the approval it pauses on, or cancel it. A turn runs on an agent worker; these routes stream its events back."},
    {"name": "sessions", "description": "The caller's own past threads, their transcripts and what is waiting for the person, for the given domain or all."},
    {"name": "runtime", "description": "What this deployment offers, for a client that should not hardcode it."},
    {"name": "usage", "description": "The caller's tenant spend and the limits that apply to it."},
    {"name": "system-runs", "description": "A service account a deployment's own pipeline uses (the mail watcher) starts a turn for one event; the team's approvers answer what it pauses on."},
    {"name": "finance", "description": "The payment-control assistant's records for the team: the evidence record of a hold (who phoned which number, who lifted it) and the overview of the payment control (open holds, the last run, the bank check)."},
    {"name": "notices", "description": "What the team channel told the tenant (the mail watcher's alerts, a system run waiting, an escalation), for the people the operator made the team."},
    {"name": "apps", "description": "Connected apps: a person's or the team's own accounts (Gmail, Notion, Slack, ...) the agent acts through, every change and send after approval. Browse the catalog, an app's accounts and the tools it gives the agent."},
    {"name": "connectors", "description": "Where the tenant's critical notices go: Slack channels the agents post escalations, handoffs and incidents to. A credential is write-only."},
    {"name": "knowledge", "description": "Knowledge pages: facts read out of the uploaded documents, reviewed by a knowledge editor and published for the assistants and the people."},
    {"name": "ingest", "description": "Upload documents into the knowledge base. Each file is a job on its own queue, with a progress stream."},
    {"name": "health", "description": "Liveness and readiness. They need no identity."},
    {"name": "web", "description": "The built-in web UI, a single page. Not part of the API a client calls."},
]


def event_streams_as_items(spec: dict[str, Any]) -> None:
    """Rewrite each `text/event-stream` body from `schema` to `itemSchema`, in place.

    The routes answer with a hand-framed StreamingResponse and name an event model under `responses=` (events.py), which FastAPI puts under
    `schema` next to a `type: string` it adds for a non-JSON class: a string that is also one of several objects, which nothing satisfies.
    What the model describes is ONE frame's data, which is what `itemSchema` says (OpenAPI 3.2, and the shape FastAPI's own SSE support
    writes into a 3.1 document): a frame's `data` is a JSON string whose `contentSchema` is the event. oasdiff reads it and reports a change
    inside it ("item schema"), so the breaking-change check sees an event change.
    """
    for path_item in spec.get("paths", {}).values():
        for operation in path_item.values():
            for response in operation.get("responses", {}).values():
                media = response.get("content", {}).get("text/event-stream")
                if media is None or "schema" not in media:
                    continue
                event = {key: value for key, value in media.pop("schema").items() if key not in ("type", "title")}
                media["itemSchema"] = {
                    "type": "object",
                    "required": ["data"],
                    "properties": {"data": {"type": "string", "contentMediaType": "application/json", "contentSchema": event}},
                }


# The routes the front door does not check (class `public` in the door's own route table, which this app may not read: it talks to the door
# over HTTP only, so tests/adapters/inbound/api/test_authlimit_routes_cover_api.py holds this list to the table). Every other operation needs a token.
PUBLIC_OPERATIONS = {("get", "/"), ("get", "/health"), ("get", "/health/ready"), ("get", "/v1/apps/{app_id}/logo"), ("get", "/v1/apps/oauth/callback")}

BEARER = {
    "type": "http",
    "scheme": "bearer",
    "bearerFormat": "JWT",
    "description": (
        "A Casdoor access token, sent to the front door (the authlimit service), which verifies it, charges the rate limit and hands this API a "
        "signed identity. This API never sees the token: the door removes it. A deployment run with `AUTH_MODE=headers` (a developer's "
        "machine, the tests) has no door and takes `X-Tenant-Id` and `X-Principal-Id` as sent instead."
    ),
}


def require_the_front_doors_token(spec: dict[str, Any]) -> None:
    """Declare the bearer scheme, require it everywhere, and say which operations the front door lets through without one, in place.

    This is the contract a client has with the deployed system, not something this process checks (its own check is the signed identity,
    deps.py), so it is written here and not as a FastAPI security dependency, which would parse an Authorization header the door strips.
    """
    spec.setdefault("components", {}).setdefault("securitySchemes", {})["bearerAuth"] = BEARER
    spec["security"] = [{"bearerAuth": []}]
    for path, path_item in spec.get("paths", {}).items():
        for method, operation in path_item.items():
            if (method, path) in PUBLIC_OPERATIONS:
                operation["security"] = []  # an operation's own list replaces the root's: none needed


def install(app: FastAPI) -> None:
    """Make `app.openapi()` return the document with this module's rewrites applied, once, to the dict FastAPI caches."""
    original = app.openapi

    def openapi() -> dict[str, Any]:
        fresh = app.openapi_schema is None
        spec = original()
        if fresh:
            event_streams_as_items(spec)
            require_the_front_doors_token(spec)
        return spec

    app.openapi = openapi  # type: ignore[method-assign]  # FastAPI's documented way to extend the document (docs: "Extending OpenAPI")
