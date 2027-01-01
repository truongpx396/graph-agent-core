# Web client

The browser UI of Graph Agent Core: React, TypeScript, Vite, Tailwind, TanStack Query (server state), Zustand (client state), oxlint and
Vitest. It talks only to the HTTP API in [`openapi.json`](../openapi.json), and renders only the documented stream events. **Changing the UI:
read [DESIGN.md](DESIGN.md) first** (what it shows and why: RUNTIME_PATTERNS.md 121).

It has **its own image and container** ([Dockerfile](Dockerfile), the `web` service; RUNTIME_PATTERNS.md 116). `make up-app` serves it at
http://localhost:8085; behind the front door (`make up-all`, production) it is https://api.localhost:8443/ or the API's domain.

`GET /` is the built `index.html`, with the sign-in mode written into its `<meta name="agent-auth">` tag, and the bundle is under
`/static/assets/` (public at the front door). In the container Caddy writes the tag from `AUTH_MODE` and `WEB_AUTH_*`
([server/agent-auth.tmpl](server/agent-auth.tmpl)); on the host the API does both (`app/adapters/inbound/api/web_auth.py`): `make web-build`
before `make serve`. Change one writer and the other with it: [server/testdata/agent-auth.json](server/testdata/agent-auth.json) holds both
to one answer (`make web-image-check`, and `tests/core/test_web_container.py`).

## Run it

```bash
make web-install        # npm ci, once (Node 22, see .nvmrc)
make serve              # the API on :8000, with AUTH_MODE=headers (the .env.example default); and a worker: make agent-worker
make web-dev            # http://localhost:5173, hot reload; proxies /chat, /ingest, /health and /usage to the API
```

`WEB_API_TARGET=http://host:port make web-dev` points at another API. An API in `identity` mode answers the dev server with 401: sign-in
redirects to the front door's own address, so it can only be tried there.

`make web-check` runs what CI runs: the generated API types are fresh, lint, type check, tests, build. `make web-image-check` builds the
image and checks what it serves.

## Layout

```
src/
  main.tsx            the entry: theme, wiring, sign-in return, render
  app/                composition: the navigation (SideNav.tsx), how the sides are arranged (layout.ts), the query client, and wiring.ts, the one place that joins features
  features/
    auth/             sign-in (authorization code with PKCE) and the Authorization header
    chat/             the live conversation: model/ (messages, event reducer, turn store, reconnect, usage), ui/ (message,
                      activity rail, approval card, composer, context meter, the outline of the questions asked)
    sessions/         "Needs you" and its notifications, the team's notices, and the conversation column: a search over the titles, system runs
                      and their tags, conversations (by domain, then last activity); a conversation's address (`#/c/<domain>/<thread>`), history, restoring a pause
    theme/            light and dark
    uploads/          the dialog that adds documents to the knowledge base, with per-file progress
    workspace/        tenant, principal, domain (from the runtime card), its example questions and the empty view
  shared/             api/ (the client, the stream parser, the contract's types), lib/, ui/ (the one set of icons)
  test/               test setup, a fake API, the architecture and design tests
```

### Rules (tests, not conventions: `src/test/architecture.test.ts`)

- `shared` knows no feature. A feature uses `shared` and its own files, and another feature only through its `index.ts`, only along an
  edge listed in the test (today: `sessions` uses `chat` and `workspace`). Anything else is joined in `app/wiring.ts`.
- Only `shared/api/http.ts` calls the app's API, so identity headers and the 401 rule cannot be skipped. The one other `fetch` is
  sign-in's code exchange with the authorization server.

### Conventions

- Server state (anything the API can be asked again) lives in TanStack Query; what only this tab knows lives in a Zustand store.
- Model output is untrusted: no raw HTML, and nothing is fetched without a click (`features/chat/ui/Markdown.tsx` says why).
- An answer is markdown from its first token. While it streams, `remend` closes what is half written (a link being typed is plain text)
  and each new word fades in; both sit inside `Markdown.tsx`, behind the same two rules. The committed answer is the model's text unchanged.
- A fenced block that names its language is highlighted (`rehype-highlight`, colours in `app/styles.css`). A ```` ```markdown ```` block shows
  what it will look like, with its source one click away: a model asked for "a Markdown document" fences it.
  Not done: bold around an unfinished `code` span shows its asterisks until the span closes; each token re-parses its whole message (smooth on
  the 2 KB answers checked, not measured on very long ones); a ```` ```markdown ```` block that itself holds a fenced block ends at the inner
  fence, as Markdown defines it; the highlighter's 37 languages are in the one bundle (about 200 KB gzipped in all, past Vite's size warning).
- The transcript follows new text only while the reader is at the end (`Transcript.tsx`).
- An answer the server named (`message_id`) can be rated (`Rating.tsx`, RUNTIME_PATTERNS.md 129).
- A stream that drops is read again with `Last-Event-ID` (`features/chat/model/stream.ts`).
- Colours are the tokens in `app/styles.css` (`bg-elevated`, `text-muted`, ...), never raw values, so both themes have one source
  (`src/test/design.test.ts`).

### The API's types

`src/shared/api/schema.gen.ts` is generated from `../openapi.json`: after `make openapi`, run `make web-api` (CI fails while it is stale, a
changed route description included, since the file carries them).
`contract.test.ts` fails when a stream gains an event type the client does not handle.

### Names the browser tests use

`tests/live/` and `scripts/checks/authlimit_web_check.py` find things by id (`#input`, `#send`, `#messages`, `#authBox`, ...), by class
(`msg`, `user`, `assistant`, `status`, `answer-text`, `draft-text`, `activity-summary`, `tool-activity-line`, `declined`, `notice` with its
`data-tone`, `approval`, `approval-question`, `approval-item`, `approval-details`, `citations`, `citation-item`) and by the button name
"Approve". `needsYou`, `notices`, `noticesSeen`, `systemRuns`, `runStopped`, `stepsButton`, `playbookSteps`, `playbookPhase`, `playbookNotLoaded`, `composerDomain`, `commandHint`, `autonomous` and `autonomousHint` are ids the tests use too, as are the classes `notice-item`,
`notice-new`, `notices-count` (in the bell, `noticesButton`) and `needs-you-count` (in the navigation's page name), `needs-you-item`, `system-run-item`, `system-run-waiting`, `system-run-stopped`, `run-start` (a run's opening in the transcript), `run-tag` (with its `data-tone`) and `playbook-step` (with its `data-status`). Keep them when restyling. The approval card is outside `#messages`, and a finished turn's tool rows are in the page only once its
`activity-summary` is clicked.

The page's frame (CHANNEL_PATTERNS.md 221) has the ids `side` (the navigation and the conversation column, a phone's drawer), `navToggle`, `domainSidebar` (the conversation column), `newChat`, `conversationSearch`, `conversationsToggle`, `conversationTitle`, `pageTitle` (every page but an open conversation), `backToRuns` (a phone's way back to the runs), `noRunOpen`, `noticesButton`, `menuButton`, `outlineButton`, `outline`, `agentInfo` and `tryAsking` (both open what the agent is for, with `suggestedQuestions`), and `attachButton`. `imageUrl` and `imageFile` are in the page only while the attach pop-up is open.

The pages are Chat, Needs you, System runs (offered to who has any; `runSearch`), Controls, Apps and Slack notices (the Connectors page in the code and the older documents) (`app/view.ts`: the address's fragment, `#/needs-you`, `#/runs`, `#/controls`, `#/connectors`, so a page can be linked and the back button works; the chat is hidden, not unmounted, so a draft and a turn in flight survive a visit). The pauses and notices are read once by the app (`useInbox` in `features/sessions/`), so the navigation's count, the bell's and a new pause's browser notification work on every page. The Connectors page is `features/connectors/`: ids `connectorsPage`, `connectorForm`, `connectorName`, `connectorUrl` (a password field: the webhook URL is a credential the API never returns), `connectorSave`, `connectorAdd`, and `nav-chat`, `nav-needs-you`, `nav-runs` and `nav-connectors` in the navigation. It uses `workspace` for its cache key (an edge in `architecture.test.ts`). The Controls page is `features/finance/` (`PaymentControlsPage.tsx`, the payment control's own page: open holds and the step each waits at, the last payment run and what it left out, the month's bank lines traced to the runs), shown only where `GET /v1/runtime` lists the `finance` agent, with `nav-controls` in the navigation; id `paymentControls`, classes `control-tile`, `hold-row`, `hold-stage`, `hold-record` (the button) and `hold-record-text` (the record, shown as text, never as HTML), `run-left-out` and `bank-line`. It reads `GET /v1/finance/overview` when opened and each minute while it is, adds up no money, and says "unknown" or "none yet" where nothing is behind a part. It uses `workspace` for its cache key (an edge in `architecture.test.ts`).

The Knowledge pages are `features/knowledge/` (RETRIEVAL_AND_MODEL_PATTERNS.md 224 to 227), with an address for each part (`route.ts`: `#/knowledge`, `/pages/<id>`, `/pages/<id>?line=<fact>`, `/pages/<id>/edit`, `/review`, `/documents`, `/documents/<id>?quote=<fact>`, `/documents/<id>/changes`, `/map?around=<id>`, `/new?title=&question=`, `/drafts/<thread>`). `nav-knowledge` is there for an editor where documents are read, and for a reader once a page is published. Ids `knowledge`, `knowledgeSide` (the column of pages), `knowledgeMap`, `findDrafts`, `keepDrafts`, and `draftKnowledge` (the book button above an open conversation, an editor's); classes `knowledge-item`, `knowledge-needs`, `knowledge-line`, `knowledge-draft`, `knowledge-cite`, `knowledge-changed`, `knowledge-sources`, `knowledge-side-page`, `knowledge-mention` (a link to another page inside a line), `knowledge-related`, `knowledge-found-text` and `knowledge-hit` (what the search box finds in the text), `knowledge-text`, `document-quote`, `knowledge-quote`, `knowledge-document`, `knowledge-found`, `knowledge-count`, `knowledge-waiting`, `fact-card`, `fact-other`, `fact-done`, `changed-page`, `document-summary`, `map-page` and `map-link`. A document's words are always drawn by `Quote`. An answer's source that is a page links to its address, so `chat` needs no edge to this feature.

A turn this page did not start in the open conversation (a system run, a teammate's message, a pause answered from Slack) is followed as it happens: `useLiveTurn` asks `GET /chat/sessions/{id}/live` when a conversation is opened and, while a team conversation is open and quiet, again after 5 s and then less often (10, 20, 40, then once a minute) for as long as nothing has started, and the store's `watch` reads the turn's events from the first (RUNTIME_PATTERNS.md 165). The playbook's steps are a button beside the context ring (`Steps`, CHANNEL_PATTERNS.md 166), there for a reader too.

## Adding a feature

A folder under `features/` with an `index.ts` as its public face; its API calls in its own `api.ts`, using `shared/api`; compose it in
`app/App.tsx`. If it needs another feature, prefer joining them in `app/wiring.ts` before adding an edge to the architecture test.
