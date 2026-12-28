# Implementation Plan: The MCP Gateway

**Spec**: [spec.md](spec.md) · **Research**: [research.md](research.md) · **Data model**: [data-model.md](data-model.md) · **Contract**: [contracts/gateway.md](contracts/gateway.md) · **Tasks**: [tasks.md](tasks.md)

**Status**: Retrospective. "What changes" and the constitution check are the original text, moved here from `spec.md` on 2026-12-27; the rest is written from the merged code.

## Summary

The two published MCP servers get a second transport. The same factories that serve them over stdio for their launcher serve them over Streamable HTTP for the verified token of each
request. One ASGI app is two OAuth 2.1 resource servers; the authorization server stays outside.

## What changes

1. **`app/mcp/gateway.py`**: one ASGI app serving `/ecorp/mcp` (scope `ecorp:read`) and `/ops/mcp` (scope `ops:read`) over Streamable HTTP, stateless. Each is its own OAuth resource: a token's
   audience must be that endpoint's URL (RFC 8707). Health (`/healthz`) and readiness (`/readyz`, 503 when the signing keys cannot be confirmed) are not routed publicly.
2. **`app/mcp/gateway_auth.py`**: `JwksCache` (fetch once, refresh on an unknown `kid` at most once per 30 s, never trust keys older than the TTL), `JwtVerifier` (signature, issuer, audience, expiry;
   an algorithm allow-list; never raises) and `TenantGate` (the operations server admits operator tenants only).
3. **The identity seam** (`app/mcp/identity.py`): `IdentitySource`, with the launcher's environment for stdio and `token_source` (tenant and principal from the verified claims) for the gateway.
   Both servers become `build_server(identity)` factories; the stdio entry points and their tests are unchanged. The gateway never reads `MCP_TENANT`/`MCP_PRINCIPAL` (a test greps for it).
4. **A `gateway` compose profile** (`make mcp-gateway-up`): Casdoor on its own Postgres, the gateway (any number of replicas), and a Caddy with local TLS on `https://mcp.localhost:8443` /
   `https://auth.localhost:8443`. Third-party images pinned by digest; the one published port is loopback.
5. **`scripts/mcp_gateway_bootstrap.py`** (`make mcp-gateway-bootstrap`): the Casdoor organizations (one per tenant, plus the operators'), the applications with their scopes and the fixed Claude
   Code callback, demo users; prints the `claude mcp add` commands. **`scripts/mcp_gateway_smoke.py`** (`make mcp-gateway-smoke`): the end-to-end check as a client does it.

## Technical Context

| | |
|---|---|
| Language and libraries | Python 3.13, `mcp` 2.x (`MCPServer`, Streamable HTTP), PyJWT, Starlette, uvicorn |
| Storage | none of its own; the tools read Postgres and Prometheus |
| Testing | hermetic with a stand-in identity provider; `make mcp-gateway-smoke` against real Casdoor |
| Constraints | stateless; keys no older than the TTL; no sandbox and no write tool behind it |

## Constitution check

- **I (tenant isolation, non-negotiable):** the `SecurityCtx` comes only from a verified token (the "stamped once upstream" rule, with the transport as the boundary); a missing or non-text
  claim is a refusal, never a default; the store's `WHERE tenant = %s` is unchanged; the live check reads `ecorp` and `other-co` rows through the real tools and each sees only its own.
- **II (approval for side effects, non-negotiable):** **no `mutating` or `outward` tool is reachable through the gateway.** Both published tools are `read_only`. The sandbox is not behind it:
  its tools are `outward`, the approval gate lives in the agent's graph, and an outside caller does not pass through that graph. Adding a write tool to either server, or exposing the sandbox,
  needs a decision on how approval works for a caller outside the graph, and an amendment to this principle if the answer is "the client's own prompt". **HUMAN**, not decided here.
- **III (fixed, typed tools):** the same two factories build the stdio and the HTTP servers; the tools, their schemas and their descriptions are one definition (a test compares the two lists).
- **IV (exactly-once):** no side-effect tool, so nothing to key. The one retry in the path (Caddy re-dialling another replica after a failed connect) applies to read-only calls only.
- **V (bounded, observable failure):** 5 s key-fetch timeout; at most one key refresh per 30 s however many tokens arrive; keys older than the TTL are not trusted; the metric, the alert and
  `/readyz` above. The honest gap is that a key outage looks like an expired login to a client (401).
- **VI (untrusted content is data):** a bearer token is untrusted input, verified before anything else and never logged; arguments and results are not logged either.
- **VII (real backends):** the unit tier replaces only the identity provider; the real one is exercised by `make mcp-gateway-smoke` and by the live run recorded in `research.md`.
- **VIII (why-first, honest gaps):** this spec, the contract, `research.md` and GRAPH_PATTERNS.md pattern 82 say what was measured and what was not.

## Project Structure

Where the code is today:

```text
app/adapters/inbound/mcp/gateway.py          # GatewayConfig, dispatch by path, health, main()
app/adapters/inbound/mcp/gateway_auth.py     # JwksCache, JwtVerifier, TenantGate
app/adapters/inbound/mcp/identity.py         # IdentitySource: launcher or token
app/adapters/inbound/mcp/{server,ops_server,audit}.py
scripts/tools/front_door_bootstrap.py        # organizations, applications, demo users
scripts/checks/mcp_gateway_smoke.py          # the end-to-end check
deploy/dev/gateway.yml                       # the compose part
tests/adapters/inbound/mcp/                  # hermetic tests
```

**Structure Decision**: a driving adapter beside the stdio servers, not a service of its own: it shares their tools and only decides whose identity a call carries.

## Complexity Tracking

| Accepted | Why | Rejected alternative |
|---|---|---|
| The gateway dispatches by exact path and enters each server's lifespan itself | each server carries its own authorization middleware, and the metadata must sit at the host root (research M3) | merging the routes into one app would share one audience and one scope |
| An outage of the signing keys looks like an expired login to a client | a stale key is never trusted | answering with keys that cannot be confirmed |
