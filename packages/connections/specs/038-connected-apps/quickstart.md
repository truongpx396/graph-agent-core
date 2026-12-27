# Quickstart: connected apps (038)

How to turn the feature on in development, try it, and record that each app was run against its real provider. Phase 1 output of [plan.md](plan.md). Written before the code; each phase corrects the part it builds.

## 1. Settings

```bash
# one key to seal credentials (add newer keys in front to rotate)
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

In `.env` (never committed):

```dotenv
CONNECTED_APPS_ENABLED=gmail,googlecalendar,googledrive,googlesheets,googledocs,notion,slack,slackbot,telegram,x,facebook
CONNECTED_APPS_KEYS=<the key above>
CONNECTED_APPS_PUBLIC_URL=https://api.localhost:8443   # the dev front door; the provider redirects to <it>/v1/apps/oauth/callback
GOOGLE_OAUTH_CLIENT_ID=...
GOOGLE_OAUTH_CLIENT_SECRET=...
# NOTION_*, SLACK_OAUTH_*, X_OAUTH_*, FACEBOOK_APP_* as each provider is set up
```

An app missing its client shows *Not set up* and has no tools; Telegram needs no client.

Apply the schema to an existing volume: `make appdata-migrate` (or `make connections-migrate` for the package alone).

## 2. Register the OAuth clients

The redirect URI is the same for every provider: `<CONNECTED_APPS_PUBLIC_URL>/v1/apps/oauth/callback`.

| Provider | Where | Development notes |
|---|---|---|
| Google | Cloud Console → APIs & Services → Credentials → OAuth client (Web) | enable the API of each app you offer (Gmail, Calendar, Drive, Sheets, Docs; Sheets and Docs also need the Drive API, which makes their files); on the consent screen add the scopes `openid`, `userinfo.email`, and per app `gmail.modify`, `calendar.events` and `calendar.freebusy`, `drive.file` and `drive.readonly`, `spreadsheets` and `drive.file`, `documents` and `drive.file`; add yourself as a test user. **While the screen is External and in Testing, refresh tokens expire after 7 days**: a connection that dies after a week is this. `gmail.modify` and `drive.readonly` are restricted scopes, so going to production needs Google's verification and a security assessment. |
| Notion | Notion's developer portal → a new public connection | give it the capabilities **read, insert and update content** (adding to a page needs update), and user information with email if accounts should show one. The person picks the pages to share at consent |
| Slack | api.slack.com/apps → one app, OAuth & Permissions | user scopes for "Slack", bot scopes for "Slack bot"; both redirect to the same URI |
| X | developer.x.com → project → app → User authentication (OAuth 2.0, confidential client) | check the access tier that allows posting, and its price, before relying on it |
| Facebook | developers.facebook.com → app → Facebook Login | development mode works for the app's admins and testers; others need App Review |

## 3. Validation scenarios

Each scenario names the user story it proves and what you should see. Hermetic checks first, then the stack.

| # | Proves | Run | Expected |
|---|---|---|---|
| V1 | the boundary (FR-030, FR-031) | `make test-connections-package`, then `pytest tests/connections/test_connections_core_boundary.py -q` | both green; adding `import app` inside the package, or `import connected_apps` in a tool module, turns one red |
| V2 | lifting it out (SC-005) | in a fresh venv: `pip install -e packages/connections[test]` and `pytest packages/connections/tests -q` with only a Postgres URL set | green without the app on the path |
| V3 | browsing (US1) | open **Apps** with no provider configured | every enabled app listed, tool counts shown, apps without a client show *Not set up*; expanding a tool shows Description, Tool ID and kind |
| V4 | connecting (US2) | **Google Calendar** → **Connect account** → consent | back on the page, account under **Yours**, *In use*; no token visible in the page, the network panel, the API logs or Langfuse |
| V5 | a connect link passed on (edge case) | start a connect, copy the provider URL, finish it in a private window | the callback refuses (`browser_mismatch`), nothing saved |
| V6 | the agent reads and asks (US3) | in an **assistant** conversation: "what's on my calendar tomorrow?", then "put a 30 minute call with bao@example.com on Friday at 10" | the read answers; the write pauses on a card naming your account and Bao; after Approve, one event in Google Calendar |
| V7 | on demand (US4) | disconnect Calendar, ask again | the connect card appears; connect in the new tab; **Continue** finishes the task |
| V8 | owner-only approval (US7) | in a shared conversation, an approver who is not you approves a send from your Gmail | refused; you can approve it |
| V9 | isolation (SC-007) | `make test-integration` (the store cases) | another tenant's and another person's connection never listed or used |

## 4. Live check per app

A row is filled when the app has been run once against its real provider: connect, one read, one write approved (where the app writes), disconnect. The date, who ran it, and what did not work go here. Until a row is filled, that app is "built, not run against the real provider", and the PR that built it says so.

The first run of the Google apps also settles what Google does not document (research.md R8 and R9). Note the answers in the row:

- Send yourself an email, open it in Gmail, **Show original**: is `X-Connected-Apps-Call` there? Without it, a second delivery of one call sends twice.
- Does the consent finish (it sends PKCE)? Does the page let you untick a scope, and does the tool then say what is missing?
- Is the sender filled in (the tool sets no `From`)?
- Cancel an event with a guest: does the guest get the email?
- Drive: make a file inside a folder you made yourself. Does Google allow it, or does the tool say it did not let this app write there?
- Drive: ask to share a file you made yourself. The tool should say the app did not make it.
- Sheets: add a row with a number, a phone number that starts with 0, a date and `=1+1`. The number adds up, and the others are texts.
- Docs: make a document with several paragraphs and accents. Are they as written?
- Notion: does the consent finish without PKCE? Reconnect the same account: is it the same row? After a disconnect, is the connection gone from Notion's settings?
- Notion: add a row with text to a database (the documentation shows Markdown under a page only). Does it have its text?

| App | Connect | Read | Write | Disconnect (revoke) | Run on, by | Notes |
|---|---|---|---|---|---|---|
| Gmail | | | | | | built (PR 7), not run |
| Google Drive | | | | | | built (PR 10), not run |
| Google Sheets | | | | | | built (PR 10), not run |
| Google Docs | | | | | | built (PR 10), not run |
| Google Calendar | | | | | | built (PR 7), not run |
| Notion | | | | | | built (PR 11), not run |
| Slack (as the person) | | | | | | |
| Slack bot | | | | | | |
| Telegram | | | | | | |
| X | | | | | | |
| Facebook Page | | | | | | |

## 5. Lifting the package into another project

V2 above is the check. What another project supplies is listed in [data-model.md](data-model.md#the-packages-host-seam-connected_appshost) (a connection source, a flow store, an identity, settings); the HTTP side is [contracts/http-api.md](contracts/http-api.md); the web screens are `web/src/features/apps/`, pointed at that contract. The package's own README carries the wiring example once it exists (delivery PR 1 in plan.md).
