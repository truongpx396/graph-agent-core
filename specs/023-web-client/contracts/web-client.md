# Contract: The Web Client and What Serves It

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md)

**Status**: Retrospective. Code: `web/src/`, `web/server/`. Tests: `web/src/test/architecture.test.ts`, `web/src/shared/api/contract.test.ts`, `tests/core/test_web_container.py`,
`tests/live/test_chat_ui.py`. The rules for changing the client are in [`web/README.md`](../../../web/README.md).

## With the API

- Every request goes through `web/src/shared/api/http.ts`, so identity headers and the rule for a 401 cannot be skipped. The one other `fetch` is sign-in's code exchange.
- In identity mode no tenant or principal header is sent.
- A request is never retried by itself: a repeated upload would index a document twice.
- Every event type the document lists is handled, or the build fails.

## With whoever serves it

| Path | What | Unbuilt |
|---|---|---|
| `GET /` | the built `index.html` with the sign-in tag written into it | 503 that names the command to run (`make serve`) |
| `/static/assets/` | the bundle, public at the front door | 404 |

## With the browser tests

Element ids and class names listed in `web/README.md` are kept; the live tests and the front-door check rely on them.

## Invariants a change must preserve

| # | Invariant | Held by |
|---|---|---|
| 1 | Model output is never parsed as HTML and fetches nothing without a click | `web/src/features/chat/ui/Markdown.test.tsx` |
| 2 | A decision on a pause is sent only by a click, once | the approval tests under `web/src/features/chat/` |
| 3 | Features cross only along listed edges | `architecture.test.ts` |
| 4 | The generated types are fresh | `make web-check` |
| 5 | Both writers of the sign-in tag agree | `make web-image-check`, `tests/core/test_web_container.py` |
