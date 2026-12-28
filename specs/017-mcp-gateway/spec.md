# Feature Specification: The MCP Gateway, the published MCP servers behind OAuth 2.1

**Feature Branch**: `017-mcp-gateway` (#199)

**Created**: 2026-10-26

**Status:** built, one PR, stacked on #195 (identity is the launcher's, never an argument) and #197 (mcp 2.x) until they merge. **Scope decision (the owner's words, 2026-10-26):** "an
scalable standalone mcp service to host ... the two mcp servers of the repo like ops or ecorp under auth2.1 that other agents like claude code can also use", with an authorization server
"like casdoor", built and tested locally. The sandbox is deliberately **not** in it (see the constitution check).

*(Reorganised 2026-12-27 into the standard files. Paths below are those of the day; [the table in the README](../README.md#reading-an-older-spec-paths-have-moved) maps them.)*

## Why

`app/mcp/server.py` and `ops_server.py` speak stdio: a child process of whoever launched it, one client each, no port, an identity taken from that person's environment (#195). That is right
for a desktop assistant on the same machine and wrong for anything else: a remote agent, a team, or more than one replica has no launcher to trust. Spec 009 named the gap (A4: "nothing
authenticates the person who starts a published server") and left it. The MCP authorization specification gives the answer for the HTTP case: the server is an OAuth 2.1 resource server,
the identity is a verified, audience-bound token on every request, and the authorization server is somebody else's job.

## User Scenarios & Testing

*(Reconstructed 2026-12-27 from the requirements and the smoke test; the spec was written without user stories.)*

### User Story 1 - A remote agent reads its own tenant's data (Priority: P1)

Someone signs in from an MCP client on another machine and calls a published tool. The tool answers for the tenant and person in their token.

**Acceptance Scenarios**:

1. **Given** no token, **When** a call arrives, **Then** it is a 401 that says where to sign in, and no tool runs.
2. **Given** a valid token for this endpoint, **When** the caller names another tenant in an argument, **Then** the answer still holds only the caller's own rows.
3. **Given** a valid token issued for another endpoint, or without this endpoint's scope, **Then** the call is refused.

### User Story 2 - Only operators reach the operations server (Priority: P1)

**Acceptance Scenarios**:

1. **Given** a token of a tenant the operator did not list, **When** it calls the operations endpoint, **Then** it is a 403, even if the authorization server issued it for that endpoint.
2. **Given** an empty list, **Then** nobody is admitted.

### User Story 3 - An operator runs several copies (Priority: P2)

**Acceptance Scenarios**:

1. **Given** three replicas, **When** many callers of different tenants call at once, **Then** any replica answers and nobody sees another's identity.
2. **Given** the signing keys cannot be confirmed, **Then** calls are refused, readiness fails, and an alert names the reason.

### Edge Cases

- A token minted without a `resource` parameter carries the client id as its audience, and is refused.
- A token with no usable tenant or principal claim reaches the tool, which refuses.
- A key the gateway does not know triggers one refresh, at most once per 30 seconds, however many such tokens arrive.

## Requirements

- **FR-001** A request without a valid token for the endpoint it names is a 401 with `WWW-Authenticate: Bearer ... resource_metadata="..."`; a valid token without the endpoint's scope is a 403
  `insufficient_scope` that names it. Neither runs a tool.
- **FR-002** A token is valid for an endpoint only if it is signed by a key in the configured issuer's JWKS with an allow-listed algorithm, has `iss` equal to the configured issuer, `aud`
  containing that endpoint's own resource URI, `exp` in the future and a `sub`. The audience of a token minted without a `resource` parameter is the client id, and is refused.
- **FR-003** The tenant and principal a tool acts for are the token's `owner` and `sub` claims (settings name them). No argument, and no launcher environment, can change them; a token without a
  usable text tenant and principal is refused by the tool, not run unscoped.
- **FR-004** The operations endpoint admits a caller only if the token's tenant is in `MCP_GATEWAY_OPS_TENANTS` (403 otherwise; empty means nobody).
- **FR-005** The gateway does not start without an issuer and a JWKS URL; plain http is accepted only for a loopback public URL or issuer and an in-network (dotless) key fetch.
- **FR-006** The verifier never raises. A token, a claim, an argument or a result never reaches a log; the audit line (`mcp_tool_call`) names server, tool, tenant, principal, outcome and duration.
- **FR-007** It is stateless: any replica answers any request, concurrent callers of different tenants never see each other's identity, and `--scale mcp-gateway=N` behind the Caddyfile load-balances.
- **FR-008** `agent_mcp_gateway_requests_total{server,outcome}` counts ok, invalid_token, jwks_unavailable and forbidden_tenant; `McpGatewayCannotCheckTokens` alerts on the last of the keys.
- **FR-009** Starting the dev compose stack requires no variable to be set (compose interpolates the whole file on every command).

## Success criteria

- **SC-001** The hermetic gateway tests pass (27 end to end in memory with the real SDK middleware and transport, 12 for the key cache and verifier, 23 for configuration; plus 12 on the compose stack and 1 on the alert: 75 new, the default tier 4,345 passed against 4,270 before), and every deliberate bug in the checks is caught: 15 mutants, 15 killed
  (no audience check, no issuer check, no expiry/subject requirement, a huge clock leeway, an open operator gate, a scope parser that raises, no key-refresh rate limit, keys that never go
  stale, no required scope, DNS-rebinding guard off, a stateful transport, ops open to every tenant, a tenant coerced to text, a fallback to the launcher's identity, an argument that moves
  the tenant).
- **SC-002** `make mcp-gateway-smoke` passes on the real stack (Casdoor 4.24.0 on Postgres, Caddy with its own CA, the gateway, the repo's Postgres): 17 checks (see `research.md`).
- **SC-003** Three replicas share traffic without sticky routing (60 of 60 calls, spread about evenly), and killing one under steady traffic failed 0 of 615 calls.

## Assumptions

- The authorization server is somebody else's job: the gateway needs an issuer URL and a JWKS URL, and nothing in it is specific to Casdoor.
- Both published servers are read-only. A write tool would need a decision on how approval works for a caller outside the graph (T022).

## Not built, and why

- **A real Claude Code login.** The OAuth browser step cannot be driven from here. The smoke test performs the identical sequence a client does (discovery, public-client PKCE with `resource`,
  bearer calls), but Claude Code itself has not been connected. **HUMAN** (T020).
- **Production wiring.** Real DNS and TLS (ACME), secret management, a production identity provider and a deployment manifest. The compose profile is for local use; the gateway needs only an
  issuer URL and a JWKS URL, and nothing in it is Casdoor-specific.
- **Per-tenant rate limits and a quota.** A valid token can call as often as the process allows. *(Closed by spec 018: the MCP routes now go through the authlimit service in limit-only mode, with per-tenant and per-person buckets and revocation.)*
- **Stale-key grace.** If the authorization server is down longer than the key TTL the gateway refuses everyone (fail closed) rather than trusting keys it cannot confirm.
- **Token revocation.** Verification is offline: an access token is good until it expires (an hour). Casdoor offers introspection; using it would put the authorization server in the request path.
- **The sandbox, and any write tool** (above).
- **Automation of many tenants.** One Casdoor organization and one application per tenant is what the bootstrap creates; at tens of tenants that wants generation from a list, not flags.
- **Hardening of Casdoor, Caddy and the database** beyond `no-new-privileges`: nobody has checked their write paths (the repo's rule is not to guess).
