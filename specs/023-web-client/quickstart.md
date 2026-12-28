# Quickstart: Validate the Web Client

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Contract**: [contracts/web-client.md](./contracts/web-client.md)

**Status**: Retrospective, written 2026-12-27. Needs Node 22 (`web/.nvmrc`).

## Tier 1: hermetic

```bash
make web-install && make web-check     # types fresh, lint, type check, unit tests, build: what CI's `web` job runs
pytest -q tests/core/test_web_container.py
```

| Requirement | Evidence |
|---|---|
| User Story 2 types and events | `web/src/shared/api/contract.test.ts`, `npm run check:api` |
| User Story 3 modules | `web/src/test/architecture.test.ts` |
| FR-002 untrusted content, tokens | `web/src/features/chat/ui/Markdown.test.tsx`, the tests under `web/src/features/auth/` |
| FR-003, User Story 4 serving | `tests/core/test_web_container.py` |

## Tier 2: with Docker

```bash
make web-image-check     # build the image and check what it serves
make test-live           # tests/live/test_chat_ui.py drives the page against a real model
```

## Tier 3: manual

1. `make serve`, `make agent-worker`, `make web-dev`; open http://localhost:5173.
2. Ask something that uses a tool, then something that writes: approve it once and reject it once. Reload during the pause; the buttons come back.
3. Open an older conversation, and upload a document.
4. Sign-in can only be tried behind the front door: `make front-door-up`, then `make authlimit-web-check`.

## Troubleshooting

| You see | It means |
|---|---|
| CI's `web` job says the types are stale | run `make openapi`, then `make web-api` |
| 503 at `/` under `make serve` | `make web-build` has not run |
| 401 in the dev server | the API is in identity mode; use header mode, or go through the front door |
