# Data Model: The MCP Gateway

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Research**: [research.md](./research.md)

**Status**: Retrospective, written 2026-12-27 from `app/adapters/inbound/mcp/`. The gateway owns **no table and no Redis key**; everything here lives in memory or in a token.

## 1. Published endpoint

| Endpoint | Server | Scope | Audience | Who |
|---|---|---|---|---|
| `/ecorp/mcp` | `ecorp-structured-data`: `query_employees` | `ecorp:read` | `<origin>/ecorp/mcp` | any tenant, its own rows |
| `/ops/mcp` | `ecorp-ops`: `fetch_metrics_summary`, `list_recent_incidents` | `ops:read` | `<origin>/ops/mcp` | tenants in `MCP_GATEWAY_OPS_TENANTS` |

## 2. Access token (issued elsewhere, verified here)

| Claim | Rule |
|---|---|
| signature | `RS256`, by a key in the configured JWKS |
| `iss` | equals `MCP_GATEWAY_ISSUER` exactly |
| `aud` | contains the endpoint's own URL |
| `exp`, `sub` | in the future; present |
| `scope` | contains the endpoint's scope |
| tenant and principal claims | named by `MCP_GATEWAY_TENANT_CLAIM` (`owner`) and `MCP_GATEWAY_PRINCIPAL_CLAIM` (`sub`); non-empty text |

## 3. Identity source (`identity.py`)

What a server asks for the tenant and principal of a call. Two implementations: the launcher's environment (stdio) and the verified token (gateway). The gateway never reads the first.

## 4. Key cache (`JwksCache`)

The issuer's public keys and the time they were fetched. Refreshed when a `kid` is unknown, at most once per 30 seconds; not used past `MCP_GATEWAY_JWKS_CACHE_SECONDS`.

## 5. Audit line

One `mcp_tool_call` log line per call: server, tool, tenant, principal, outcome, duration. Never the token, a claim, an argument or a result.

## 6. Settings

| Setting | Default |
|---|---|
| `MCP_GATEWAY_PUBLIC_URL` | `https://mcp.localhost:8443` |
| `MCP_GATEWAY_ISSUER`, `MCP_GATEWAY_JWKS_URL` | empty; the gateway does not start without both |
| `MCP_GATEWAY_TENANT_CLAIM` / `MCP_GATEWAY_PRINCIPAL_CLAIM` | `owner` / `sub` |
| `MCP_GATEWAY_OPS_TENANTS` | empty: nobody |
| `MCP_GATEWAY_JWKS_CACHE_SECONDS` | `300` (at least 30) |

## 7. Metric

`agent_mcp_gateway_requests_total{server, outcome}`: `ok`, `invalid_token`, `jwks_unavailable`, `forbidden_tenant`.
