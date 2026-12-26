# Contract: Connectors

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md)

**Status**: Retrospective. Shapes: [`openapi.json`](../../../openapi.json). Code: `app/agent/runtime/connectors.py`, `app/ports/outbound/connectors.py`. Tests: `tests/agent/runtime/test_connectors.py`,
`tests/adapters/inbound/api/test_connectors_endpoint.py`, `tests/adapters/outbound/postgres/test_connectors_sql.py`. Reasoning: [`CHANNEL_PATTERNS.md`](../../../docs/CHANNEL_PATTERNS.md) 137.

| Request | Answer |
|---|---|
| `GET /v1/connectors` | the tenant's connectors, each with `webhook_hint` (the last four characters) |
| `POST /v1/connectors` | created; 422 for an address that is not Slack's; 409 over `MAX_CONNECTORS_PER_TENANT`; 403 for someone not in `CONNECTORS_ADMINS` |
| `PUT /v1/connectors/{id}` | changed; without an address the stored one is kept; 404 for another tenant's id |
| `DELETE /v1/connectors/{id}` | removed; 404 as above |
| `POST /v1/connectors/{id}/test` | one message is sent; the answer says whether it arrived, or why not |

Delivery: a domain's notice goes to every enabled connector of the tenant in the tool's context that names the domain or names none. Each is its own attempt, best effort, never retried by the tool.

## Invariants a change must preserve

| # | Invariant | Held by |
|---|---|---|
| 1 | The address is never read back through the API, a log or an error | `test_connectors_endpoint.py`, `test_connectors.py` |
| 2 | Every statement filters on the tenant and the id | `test_connectors_sql.py` |
| 3 | The server calls only `hooks.slack.com`, and follows no redirect | `test_connectors.py` |
| 4 | The model cannot choose a destination | no tool takes one |
