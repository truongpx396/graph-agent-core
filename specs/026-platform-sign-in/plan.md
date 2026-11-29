# Design: a platform sign-in that cannot approve

**Spec**: [spec.md](spec.md). Nothing here is built.

## What was measured

A throwaway Casdoor 4.24.0 (the version the stack pins) with invented data, 2026-11-29.

| Asked for | Result |
|---|---|
| Machine token (client credentials), scope `api:chat`, with or without `resource` | Issued. `aud` is **the client id** (`resource` is ignored), `owner` is **`admin`** (not the application's organization), `sub` is `admin/<application>`, no refresh token |
| Machine token asking for a scope the application does not declare | Refused, `invalid_scope` |
| A person, through an application declaring only `api:chat`, asking for `api:approve` | Refused, `Invalid scope` |
| The same, asking for `api:chat` | Issued: `aud` is the API, `owner` the organization, `sub` the person, with a refresh token |
| A person, through an application declaring both | Issued with both scopes |
| A machine token from an application without that grant | Refused |

Two things follow:

1. **An application cannot issue a permission it does not declare.** That is enough to give a platform a sign-in that cannot approve.
2. **Machine tokens cannot be accepted as they are.** Every one says `owner: admin`, so reading the tenant from it would put all tenants' machine clients in one tenant (Principle I). The door refuses them today, on the audience.

## The design

| Part | Change |
|---|---|
| Sign-in setup (`front_door_bootstrap.py`) | `api-<tenant>` declares `api:chat` and `api:approve`. New: `--platform <name>=<return address>` makes `platform-<name>-<tenant>` declaring `api:chat` only |
| This app's clients | `WEB_AUTH_SCOPE` defaults to `api:chat api:approve` (web page, CLI, Telegram) |
| API | The identity the door signs already carries the scopes; the API reads them. `POST /chat/resume` with `approved: true` needs the scope named by a new setting, `APPROVAL_REQUIRED_SCOPE` (empty: off). Refused with 403 `forbidden` before anything is queued, and counted |
| Front door (Go) | **No change.** It cannot see whether a resume approves or declines, and it already requires `api:chat` |
| Docs | The guide's identity section, `.env.example`, a pattern in ACCESS_PATTERNS.md |

About 300 hand-written lines, one pull request. No schema change; the API gains one 403, a minor version.

**A platform acting as itself** is an ordinary user with its own platform client. An operator signs that user in once in a browser and hands the platform the tokens, never the password.

### Turning it on

1. Release the change. Run `make front-door-bootstrap`. Nothing is enforced yet.
2. People sign in again, or wait for their tokens to expire (seven days at the default lifetime).
3. Set `APPROVAL_REQUIRED_SCOPE=api:approve`.

## What it does not protect against

- **A password.** Whoever has one can sign in through `api-<tenant>` and approve.
- **A platform whose return address is added to `api-<tenant>`.** Platforms go on their own client, never on that one.
- **Header mode**, which has no scopes.

## To verify while building

- That a refresh cannot widen a token's scopes (an old refresh token must not gain `api:approve`).
- How long a platform can keep itself signed in by refreshing, and what an operator does when it lapses.
- That Casdoor's merge of its init file adds the scope to an application that already exists.

## Decisions for you

| Question | Recommended | Alternative |
|---|---|---|
| May a platform **decline**? | Yes: declining only restricts, and it can already cancel | Require the permission for both answers (then the front door could enforce it) |
| Enforced from the start? | No, off until switched on, so nobody's approvals break | On by default: everyone must sign in again at once |
| Machine credentials? | Not now: the user-and-platform-client route needs no new trust | Map each machine client to a tenant in the front door's configuration, and accept its client id as audience (Go change) |

## Constitution check

- **I, tenant isolation**: the tenant still comes only from the verified token; machine tokens stay refused.
- **II, mandatory approval**: strengthens it. No new path approves anything.
- **V, observable**: refused approvals are counted.
- **VII, tests**: hermetic tests for the check, and the sign-in behaviour above repeated against a real Casdoor.
- **VIII, honest gaps**: the three limits above go into the guide.
