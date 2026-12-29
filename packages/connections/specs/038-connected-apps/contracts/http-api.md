# HTTP contract: connected apps (038)

Phase 1 output of [plan.md](../plan.md).

The package's handlers (`connected_apps.http`, research.md R11) implement these; a host mounts them. In the agent app they sit behind the front door under `/v1/apps`, tagged `apps` in `app/adapters/inbound/api/openapi.py`, each with a request in `bruno/apps/`. The identity is the host's: the agent app's verified `SecurityCtx` becomes `connected_apps.Identity`. A request without one is 401 before any handler runs.

Errors use the host's error body. Every 404 for a connection means "not yours or not there"; the two cases are never told apart.

## Reading

The web client serves one page, `/`, and names its pages in the fragment (`/#/apps`, `/#/apps?q=mail&tab=connected`, `/#/apps/gmail`), so every `return_to` below is a fragment address on `/`.

### `GET /v1/apps`

Query: `q?` (≤ 100), `category?`, `tab` = `all` | `connected` | `shared` (default `all`).

```json
{
  "counts": {"all": 11, "connected": 2, "shared": 0},
  "categories": [{"id": "communication", "name": "Communication", "count": 4}],
  "apps": [
    {"id": "googlecalendar", "name": "Google Calendar", "category": "productivity",
     "logo_url": "/v1/apps/googlecalendar/logo", "tool_count": 5,
     "configured": true, "active_connections": 1, "scopes_allowed": ["personal", "team"]}
  ]
}
```

`connected` counts the caller's own connections and the team's. `shared` counts team connections. An app not in `CONNECTED_APPS_ENABLED` is absent; one enabled but missing its client has `configured: false`. Front door class: `read`.

### `GET /v1/apps/{app_id}`

```json
{
  "id": "gmail", "name": "Gmail", "description": "…", "logo_url": "/v1/apps/gmail/logo",
  "configured": true, "method": "oauth2", "scopes_allowed": ["personal", "team"],
  "can_manage_team": false,
  "accounts": {
    "yours": [{"id": "6f1c…", "name": "lan@example.com", "account": "lan@example.com", "label": null, "status": "active",
               "in_use": true, "connected_at": "2026-12-23T08:00:00Z", "last_used_at": null,
               "missing_scopes": [], "blocked_tools": []}],
    "team":  []
  },
  "tools": [
    {"tool_id": "GMAIL_CREATE_DRAFT", "title": "Create a draft", "description": "…",
     "tier": "mutating", "asks_first": true,
     "arguments": [{"name": "to", "type": "array<email>", "required": true, "description": "…"}]}
  ]
}
```

`missing_scopes` is what the person did not allow at the provider (Google's page starts with every box unticked), and `blocked_tools` the titles of the tools that need it.

`name` is the person's name for the account, else the provider's; `account` is always the provider's, so a renamed account still says which one it is. An approval card shows both (`Work (lan@example.com)`).

404 for an app id not offered. Front door class: `read`.

### `GET /v1/apps/{app_id}/logo`

The SVG from the package's assets, `Cache-Control: public, max-age=86400`. Public at the front door (no personal data, needed by `<img>` without a token).

## Connecting

### `POST /v1/apps/{app_id}/connections`

Body for an OAuth app: `{"scope": "personal" | "team", "return_to": "/#/apps/gmail"}`.
Body for a secret app: `{"scope": "personal" | "team", "secret": "<≤ 512>", "return_to": "…"}`.

OAuth app, **200**:
```json
{"authorize_url": "https://accounts.google.com/o/oauth2/v2/auth?…"}
```
and `Set-Cookie: ca_flow=<random>; HttpOnly; Secure; SameSite=Lax; Path=/v1/apps/oauth/; Max-Age=600`. The client then navigates the window (or a new tab, for the in-chat card) to `authorize_url`.

Secret app, **201**: the new account as in `accounts.yours[]`. **422** when the provider refuses the secret (`{"detail": "Telegram did not accept this bot token."}`), and nothing is stored.

**403** `team` without `can_manage_team`; **409** a scope the app does not allow (`slackbot` with `personal`); **409** the app is not configured; **422** a `return_to` that is not a path on this site. Front door class: `upload`.

### `GET /v1/apps/oauth/callback`

Query: what the provider sends (`code`, `state`, or `error`). No bearer token; the `ca_flow` cookie is required. `public` in `routes.json`, and charged to the network address by `import address_limit signin` in the gateway Caddyfile.

Always answers **303** to `return_to` with `connected=<app_id>` or `connect_error=<kind>` added to the query of its fragment (`/#/apps/gmail?connected=gmail`), where `kind` is one of `denied`, `expired`, `browser_mismatch`, `provider_error`, `other_account` (a reconnect that came back signed in to another account), `nothing_shared` (the person shared no Page), and clears the cookie. Nothing is stored for any error. The page at `return_to` turns the kind into words. When `return_to` is the in-chat card's landing page (`/#/apps/connected`), that page says "Connected. You can close this tab."

When one sign-in gave several accounts (a person's Facebook Pages), nothing is stored yet and the outcome is `choose=<key>&app=<app_id>`. A reconnect never asks: it takes the account it was for.

### `GET /v1/apps/{app_id}/choices/{choice}`

`choice` is that key. **200** with `{"accounts": [{"id": "77/10", "name": "Acme Shop"}]}`. It lasts as long as a flow (`CONNECTED_APPS_FLOW_TTL_SECONDS`), and only for the person who started it: everyone else, and a key that ran out or was used, gets the same **404**. Front door class: `read`.

### `POST /v1/apps/{app_id}/choices/{choice}`

Body `{"account_id": "77/10"}`. **201** with the account, as in `accounts.yours[]`. The key is spent, and the credentials of the others with it. **403** for the team's when the caller may no longer manage it. Front door class: `upload`.

### `POST /v1/apps/connections/{connection_id}/reconnect`

Body `{"return_to": "…"}`. As the OAuth start, for the same app and scope; the callback replaces this connection's credentials (FR-014). Signing in to a different account changes nothing (`connect_error=other_account`), and an account disconnected meanwhile does not come back (`expired`). **409** for a secret app: connecting the same bot again with its new token restores its row. 404 for a connection that is not the caller's (or, for a team one, when the caller cannot manage the team). Front door class: `upload`.

## Managing

### `PATCH /v1/apps/connections/{connection_id}`

Body: any of `{"label": "<1..60>" | null, "in_use": true}`. `in_use: false` is refused (choose another one instead), and so is a body that changes nothing (422). `label: null` goes back to the provider's name; characters that cannot be seen are dropped from a name, because the approval card shows it. Returns the account. 404 as above. Front door class: `upload`.

### `DELETE /v1/apps/connections/{connection_id}`

Revokes at the provider where it can (research.md R13), deletes the credentials, writes the audit event. **200** with `{"revoked_at_provider": true | false | null, "still_used": true | false}`: `false` when the provider did not confirm (the local credentials are deleted all the same); `null` when it was not asked, because it has no revoke endpoint or, with `still_used: true`, because another account here acts through the same sign-in and this provider withdraws all of them at once (Google). When the account was *In use*, the next one of the same group takes its place. 404 as above. Front door class: `upload`.

## What a tool result looks like to a client

A connected-app tool's result reaches the client the way every tool result does (the turn's events). A refusal is a JSON object in the result text that the web client recognises:

```json
{"connected_apps_refusal": {"kind": "not_connected", "app": "googlecalendar", "app_name": "Google Calendar",
                            "message": "Google Calendar is not connected for you or your team."}}
```

The web client renders `not_connected` and `needs_reconnect` as the connect card (FR-046); every other kind is shown as text.

A client never sees a tool's result text, only the turn's events, so for those two kinds the call's `tool_end` event is `refused` (`kind: blocked`) and carries the same four fields as `connect` (delivery PR 5):

```json
{"type": "tool_end", "tool": "googlecalendar_find_event", "call_id": "call_1", "outcome": "refused", "kind": "blocked",
 "connect": {"kind": "not_connected", "app": "googlecalendar", "app_name": "Google Calendar", "message": "Google Calendar is not connected for you or your team."}}
```

A write whose app is not connected is told so at once, without an `approval_required` first: no approval could make it run (docs/TOOL_PATTERNS.md 215).

The card's **Connect** starts the flow in a new tab with `return_to=/#/apps/connected` (a page that says it worked); **Continue** sends "I connected Google Calendar. Please continue." as the person's own message. `connect` is not kept with an answer's steps, so a reopened conversation shows no card. `tests/contract/recordings/connect-first.json` is the recorded sequence, and the Paperclip adapter's replay reads it too.
