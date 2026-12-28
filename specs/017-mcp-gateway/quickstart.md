# Quickstart: Validate the MCP Gateway

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Contract**: [contracts/gateway.md](./contracts/gateway.md)

**Status**: Retrospective, written 2026-12-27. **Activate the venv**: `source .venv/bin/activate`.

> A green Tier 1 replaces the identity provider with a stand-in. Only Tier 2 shows that a real authorization server's tokens are read correctly.

## Tier 1: hermetic (no services)

```bash
pytest -q tests/adapters/inbound/mcp
```

**Expected** (observed 2026-12-27): `143 passed`. The folder also holds the tests of the stdio servers.

| Requirement | Evidence |
|---|---|
| FR-001 to FR-004, FR-007 answers, audience, identity, operator gate, concurrent callers | `tests/adapters/inbound/mcp/test_gateway.py` |
| FR-002, FR-006 the verifier and the key cache, with a movable clock | `tests/adapters/inbound/mcp/test_gateway_keys.py`, `test_gateway_vectors.py` |
| FR-005 configuration that must not start | `tests/adapters/inbound/mcp/test_gateway_config.py` |
| III one definition for both transports | `tests/adapters/inbound/mcp/test_published_servers_over_stdio.py` |

## Tier 2: the real stack (Docker; manual, never CI)

```bash
make up && make front-door-up      # Casdoor, authlimit, Caddy and the gateway behind it
make mcp-gateway-smoke             # the sequence an MCP client performs, with throwaway users
```

## Tier 3: a real MCP client

Follow "Registering a client" in the [contract](contracts/gateway.md). **Nobody has done this yet** (T020): record what happens.

## Troubleshooting

| You see | It means |
|---|---|
| 401 with a token that looks right | its audience is the client id: the client did not send `resource` |
| 421 | the request's Host is not the public one |
| 403 `forbidden` on `/ops/mcp` | the token's tenant is not in `MCP_GATEWAY_OPS_TENANTS` |
| `/readyz` is 503 | the signing keys cannot be confirmed; the alert is `McpGatewayCannotCheckTokens` |
