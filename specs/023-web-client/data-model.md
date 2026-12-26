# Data Model: The Web UI as a React Application

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Research**: [research.md](./research.md)

**Status**: Retrospective, written 2026-12-27 from `web/src/`. The client owns **no server-side data**: it holds a view of what the API keeps, and a little of its own in the browser.

## 1. Where each kind of state lives

| State | Kept in | Examples |
|---|---|---|
| Server state, which can be asked for again | TanStack Query | conversations, history, the runtime card, an upload's request |
| The live turn | a Zustand store around the reducer in `web/src/features/chat/model/` | messages, activity, a pause, the reconnect position |
| What only this tab knows | Zustand stores of a feature | the chosen domain, the theme |
| The access token | `sessionStorage`, sent only to this origin | sign-in |
| The conversation on screen | the address: `#/c/<domain>/<conversation>` | |

## 2. Modules

| Layer | Rule |
|---|---|
| `shared/` | knows no feature |
| `features/<name>/` | uses `shared` and its own files; another feature only through its `index.ts`, along the edges listed in `web/src/test/architecture.test.ts` |
| `app/` | joins features (`wiring.ts`) |

## 3. The contract's types

`web/src/shared/api/schema.gen.ts`, generated from `openapi.json`; never edited.

## 4. The sign-in tag

`<meta name="agent-auth">` in the served `index.html`: the sign-in mode and what a browser needs to start it. It has two writers, the web container's Caddy
(`web/server/agent-auth.tmpl`) and the API (`app/adapters/inbound/api/web_auth.py`); `web/server/testdata/agent-auth.json` holds both to one answer.
