# Design: trusted platforms

**Spec**: [spec.md](spec.md). Nothing here is built.

## How a request travels

```
Platform ── signs a token with its private key ──▶ Caddy ──▶ front door ──▶ API
                                                          checks it against the     trusts only what the
                                                          platform's registration   front door signs (as today)
```

No account here, no sign-in server in the path, no secret shared.

## What changes

| Part | Change |
|---|---|
| Front door (Go) | Accepts a second kind of token. A token whose `iss` names a registration is verified with that platform's public key (RS256), then: addressed to this API, expires within 5 minutes, tenant listed. The identity it signs for the API carries the platform-marked tenant and user. It also checks the domain (`X-Domain`; absent means `ecorp`), the approval switch (on `POST /chat/resume`) and a limit for the platform as a whole |
| Registry | A file the front door reads at start |
| API | One log line for each approval answer. Nothing else: it already trusts only the identity the front door signs |
| Docs | The guide's identity section, a pattern in ACCESS_PATTERNS.md, the shared token test vectors |

A registration, and the claims of a token it signs:

```json
{"name": "acme-crm", "public_key_file": "acme-crm.pem", "tenants": ["north", "south"], "domains": ["support", "sales"], "approve": true, "per_minute": 120}
```
```json
{"iss": "acme-crm", "aud": "https://api.example.com", "tenant": "north", "sub": "alice", "iat": 1795900000, "exp": 1795900300}
```

**Blocking one user** needs something new. `authlimit revoke` voids only tokens signed before it, and a platform signs a new one for each request, so the build adds a block that stays until it is removed.

About 500 hand-written lines and their tests, mostly Go, in two pull requests: verification and registry, then domains, approval switch, limits and guide.

## Approval is on by default

The reason is that a platform acts on its own tenants' data. What that does and does not cover:

| Reached by an approved or automatic call | Whose |
|---|---|
| Conversations, memories, documents, support tickets, CRM records, sandboxes | The platform's own tenant |
| `ops` domain: the incident log and the deployment's metrics | **The whole deployment.** Not offered to a platform unless listed |
| Team channel: a support escalation, a sales handoff | **Yours.** The message starts with the tenant, so it names the platform |
| Web fetches and searches, model calls | Your network and your bill: bounded by the limits and the tenant spend caps |

Tenants are listed one by one, so a platform cannot create tenants to get past a per-tenant spend cap.

**What you are trusting.** The pause still happens, but its answer comes from the platform, and nothing proves a person gave it. The constitution (II) says an unattended caller must never approve. So the build includes an amendment saying that a registered platform's answer stands for its user's, on the condition in FR-010, with `unattended` where there is nobody to ask. It goes through `/speckit-constitution` in the same pull request.

## Decisions taken here (change any)

| Question | Chosen |
|---|---|
| Approval by default | Yes (asked for) |
| `ops` for platforms | Off unless listed |
| Support escalation and sales handoff to your team channel | Allowed |
| Which tenants | Listed in the registration; no wildcard |
| Where the key comes from | A public key file. A key URL the door fetches can follow |

## To verify while building

- That Caddy passes `X-Domain` to the door, and that the door and the API cannot read it differently (a repeated header).
- A separator for marking names that is safe everywhere a tenant or user id is used (queue keys, vector filters, conversation ids) and that a native id cannot contain.
- With credits enforced, a new tenant has none until topped up.

## Later: platforms acting for people who have accounts here

Not needed for platforms with their own users. Measured on a throwaway Casdoor 4.24.0 for it: a client cannot issue a permission it does not declare, so such a platform can be given a sign-in that runs turns and cannot approve; and a machine (client-credentials) token says `owner: admin` whatever organization the client belongs to, so it must not be accepted as a tenant (it is refused today, on the audience).

## Constitution check

- **I, tenant isolation**: the tenant comes from a signed token of a registered platform, restricted to its list and marked with its name; anything else is refused.
- **II, mandatory approval**: no pause is skipped; who may answer one widens, by the amendment above.
- **V, observable**: refusals counted by reason, approval answers logged.
- **VII, tests**: the shared token vectors gain platform cases, held by both languages.
- **VIII, honest gaps**: the table above goes into the guide.
