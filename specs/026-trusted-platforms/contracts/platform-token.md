# Contract: a registered platform and its token

Read by the front door (`services/authlimit`). Held by its tests and by the shared vectors in `testdata/auth-vectors/platform.json`.

## The registry

`AUTHLIMIT_PLATFORMS_FILE` names a JSON file, read at start. Empty means no platform. A file that cannot be read exactly stops the start.

```json
{"platforms": [
  {"name": "acme-crm", "public_key_file": "acme-crm.pem", "tenants": ["north", "south"], "domains": ["support", "sales"], "approve": true, "per_minute": 120}
]}
```

| Key | Rule |
|---|---|
| `name` | `[a-z][a-z0-9-]{0,31}`, unique. The token's `iss` |
| `public_key_file` | Relative to the registry file. 1 to 3 PEM public keys, RSA of 2048 bits or more. A private key is refused |
| `tenants` | At least one. `[A-Za-z0-9][A-Za-z0-9._-]{0,63}`. No wildcard |
| `domains` | At least one. The `X-Domain` values it may send |
| `approve` | Optional, **default `true`**. `false` refuses `POST /chat/resume` |
| `per_minute` | 1 to 10000: the platform's own bucket, with a burst of the same number |

Any other key is refused.

## The token

`Authorization: Bearer <JWT>`, signed RS256 with the platform's private key.

| Claim | Rule |
|---|---|
| `iss` | The registration's `name` |
| `aud` | Contains the API's address (`AUTHLIMIT_AUDIENCE`) |
| `tenant` | One the registration lists |
| `sub` | The platform's user: `[A-Za-z0-9._@:\|=+-]{1,128}` |
| `iat`, `exp` | Both required; `exp - iat` at most 300 seconds |
| `nbf` | Optional, honoured |

No `kid` or `scope` is needed. Clock tolerance is `AUTHLIMIT_CLOCK_LEEWAY` (10 seconds). A token may be reused until it expires.

## What the door does

The identity it signs for the API names `<name>~<tenant>` and `<name>~<sub>`. A token from the deployment's own sign-in server whose tenant or
person contains `~` is refused while any platform is registered.

In order: verify; check the registration; refuse a blocked or revoked person; charge the tenant's and person's buckets; charge the platform's.

| Answer | Reason (metric label and log) |
|---|---|
| 401 | `bad_algorithm`, `bad_signature`, `bad_issuer`, `bad_audience`, `expired`, `not_yet_valid`, `no_issue_time`, `lifetime_too_long`, `bad_claims`, `revoked` |
| 403 | `tenant_not_listed`; `domain_not_listed` (also a repeated `X-Domain`); `route_not_allowed` (a route not in `routes.json`, or an unclean path); `approval_not_allowed` |
| 429 | a bucket is empty |

A removed registration's tokens are 401. On the MCP routes a platform's token is passed through with no identity, and the MCP gateway refuses it.

## Operator commands

`authlimit block --tenant <name>~<tenant> --sub <name>~<sub>` refuses that person until `authlimit unblock`. `authlimit revoke` only voids tokens
already signed, which stops nothing for a platform that signs a new one each time. Blocks live with the revocations in Redis.
