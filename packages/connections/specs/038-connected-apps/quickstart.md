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
CONNECTED_APPS_PUBLIC_URL=https://localhost:8443   # the provider redirects to <it>/v1/apps/oauth/callback; the dev Caddy passes it on to https://api.localhost:8443, where you sign in
GOOGLE_OAUTH_CLIENT_ID=...
GOOGLE_OAUTH_CLIENT_SECRET=...
# NOTION_*, SLACK_OAUTH_*, X_OAUTH_*, FACEBOOK_APP_* as each provider is set up
```

**The Google apps over Google's MCP servers** (optional now, required for most deployments from 2027-02-01: research.md R16). In the Google Cloud project that holds the OAuth client:

1. Enable the MCP service of each app you offer. Docs and Sheets need Drive's too, which makes their files:

   ```bash
   gcloud services enable gmailmcp.googleapis.com calendarmcp.googleapis.com drivemcp.googleapis.com docsmcp.googleapis.com sheetsmcp.googleapis.com --project=<project>
   ```

   In the console they are **Gmail MCP API**, **Google Calendar MCP API** and so on, under APIs & Services → Library. The ordinary APIs stay enabled: some tools still use them.
2. Google Auth Platform → Clients → your client → select **Use this client for an AI-powered agent**. If it cannot be changed, make a new client; every Google account then has to be connected again.
3. Set `CONNECTED_APPS_GOOGLE_MCP=gmail,googlecalendar,googledrive,googlesheets,googledocs` (or some of them) and recreate the API and the agent worker.

If every Google account asks to be reconnected after that, step 2 is missing: Google calls the token invalid. The worker's log says so. Sending mail, events with guests, cancelling, sharing a file, adding rows and changing cells still go over the ordinary APIs.

An app missing its client shows *Not set up* and has no tools; Telegram needs no client.

Apply the schema to an existing volume: `make appdata-migrate` (or `make connections-migrate` for the package alone).

## 2. Register the OAuth clients

The redirect URI is the same for every provider: `<CONNECTED_APPS_PUBLIC_URL>/v1/apps/oauth/callback`.

| Provider | Where | Development notes |
|---|---|---|
| Google | Cloud Console → APIs & Services → Credentials → OAuth client (Web) | enable the API of each app you offer (Gmail, Calendar, Drive, Sheets, Docs; Sheets and Docs also need the Drive API, which makes their files); on the consent screen add the scopes `openid`, `userinfo.email`, and per app `gmail.modify`, `calendar.events` and `calendar.freebusy`, `drive.file` and `drive.readonly`, `spreadsheets` and `drive.file`, `documents` and `drive.file`; add yourself as a test user. **While the screen is External and in Testing, refresh tokens expire after 7 days**: a connection that dies after a week is this. `gmail.modify` and `drive.readonly` are restricted scopes, so going to production needs Google's verification and a security assessment. |
| Notion | Notion's developer portal → a new public connection | give it the capabilities **read, insert and update content** (adding to a page needs update), and user information with email if accounts should show one. The person picks the pages to share at consent |
| Slack | api.slack.com/apps → one app **of its own** (not the approvals bot's, specs/030), OAuth & Permissions | **User** token scopes for "Slack": `search:read`, `channels:read`, `groups:read`, `im:read`, `mpim:read`, `users:read`, `chat:write`. **Bot** token scopes for "Slack bot": `channels:read`, `channels:history`, `users:read`, `chat:write`. Leave token rotation and PKCE off (neither can be turned off again). The redirect URL must be https. The client id and secret are under Basic Information. After connecting the bot, invite it to a channel (`/invite @its-name`) |
| Telegram | @BotFather in Telegram: `/newbot`, or `/token` for a bot you have | no client: add `telegram` to `CONNECTED_APPS_ENABLED`, and each person pastes their bot's token on the Apps page. Do not use the deployment's own bot (`TELEGRAM_BOT_TOKEN`). Open the bot and press Start before it can write to you. A group's or a channel's @name can be given as it is; your own chat's number is `message.chat.id` in the bot's `getUpdates` |
| X | console.x.com → your app → User authentication settings | type **Web App** (a confidential client), permission **Read and write**, the redirect URI above and any website address. The client id and secret are the **OAuth 2.0** ones, not the API key. **It costs money**: buy credit there and set a spending limit. On 2026-12-28 a post was $0.015 ($0.200 with a link in it), a reply to somebody who mentioned you $0.010, each post read $0.005 ($0.001 for your own) and a person looked up $0.010. X asks that the person sees exactly what is posted and agrees to it, which the approval card does |
| Facebook | developers.facebook.com → My Apps → Create app → the use case **Manage everything on your Page** → its login product (a new app gets **Facebook Login for Business**, which works too) → Settings: the redirect URI above under Valid OAuth Redirect URIs | a new app has only the first of these, so under the use case → Customize add the rest, or Facebook answers "Invalid Scopes": `pages_show_list`, `pages_read_engagement`, `pages_read_user_content`, `pages_manage_posts`, `pages_manage_engagement`. The id and secret are under App settings → Basic. Leave **Require app secret** (Advanced) off. In development mode only people with a role on the app can connect; anyone else needs Meta's App Review. The person must manage the Page. **Facebook's consent preselects every Page they have, now and later**: choose the second option there and tick the one Page |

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

The first run of the Google apps (2026-12-27, one test account, the dev stack in identity mode) settled what Google does not document (research.md R8 and R9):

- The consent finishes with PKCE, and with `https://localhost:8443` as the redirect host.
- Every box on Google's page starts **unticked**, and a person can go on without ticking one. The connection is then saved with less than was asked. The tool says it lacks a permission, the account's row names the tools that cannot run, and **Reconnect** asks only for what is missing and keeps the same row.
- Gmail keeps `X-Connected-Apps-Call`, so a second delivery of one call finds the first email. Google fills in the sender.
- Drive lets this app make a file inside a folder the person made by hand, and refuses to share that folder, with the reason said.
- Sheets: `1200` is a number; a phone number that starts with 0, a date and `=1+1` stay texts.
- Docs: several paragraphs with Vietnamese accents are as they were written.
- On demand (V7): the connect card, the new tab, and **Continue** finish the task.
- Disconnecting one of several Google apps leaves the access listed at Google, because they share one sign-in; the page says so.

The first run of Notion (the same day, one test workspace) settled:

- The consent finishes without PKCE, and with `https://localhost:8443` as the redirect host. **It preselects the person's first workspace**, on a reconnect too: pick the right one in the corner.
- A reconnect that adds a page keeps the same row. After a disconnect the agent has no access, and Notion's consent page still has the pages that were shared ticked.
- A new row of a database has its text, and accents and line breaks are as they were approved.
- A new page whose text starts with its only `# heading` lost it; an empty paragraph in front keeps it.

The first run of Slack and the Slack bot (2026-12-28, one test workspace with one member) settled:

- Both consents finish, with only the scopes asked for and with `https://localhost:8443` as the redirect host.
- `<!channel>`, `@channel`, `&` and `<` arrive as they were typed and ping nobody, and a link has no preview. `*bold*` is Slack's own markup: it shows as bold.
- **A reply to a message that does not exist is posted to the whole channel, with no error.** The tool now asks for the message first and sends nothing when it is not there.
- The bot cannot read or post in a channel it was not invited to, and the answer says so.
- The two connections are apart: disconnecting either leaves the other working. **Disconnecting the bot takes it out of its channels**, and a reconnect does not put it back: invite it again.

The first run of Telegram (2026-12-28, one bot, its owner's own chat and one public channel) settled:

- A token of the wrong shape is refused without a call, and a made-up one of the right shape by Telegram. Neither, nor the real one, was in a log line or a trace.
- A chat is found by its number, its `@name` or its `t.me` link. A chat the bot does not know is "cannot see that chat", and nothing is sent.
- `*bold*`, `_it_`, `<b>`, `&`, `<`, Vietnamese accents and an emoji arrive as they were typed, and a link has no preview (read on the channel's public page).
- A token typed into the chat reaches the model as `[Telegram bot token removed]`.
- After a disconnect the page says that the token still works and how to replace it, and the conversation shows the connect card. The run was first asked to approve a message with "none connected" as its account, which could send nothing; that is fixed for every app (docs/TOOL_PATTERNS.md 215).
- **A public channel can be looked up by a bot that is not in it.** So a found chat is not yet one the bot may write to.
- The first connect took 18.5 seconds, nearly all of it Telegram's answer, under a limit of 20. No later call took as long.

The five Google apps over Google's MCP servers (2026-12-28, the same test account and stack, `CONNECTED_APPS_GOOGLE_MCP` naming all five):

- Every call was refused at first: the protocol wants the method and the tool's name in headers too. Fixed (docs/TOOL_PATTERNS.md 216).
- `update_values` stored `008` as the number 8. Changing cells is back on REST, and there `008` and `1/2` stay texts (217).
- The scopes asked for are enough, `suggest_time` for another address included. The connected accounts did not have to be connected again.
- Drafts are listed newest first, and an asked-for draft already there is recognised.
- The new spreadsheet's first sheet was named in the account's language, and the model guessed `Sheet1`. The tools now answer with the real names (217).
- What the model says it stored is not evidence: it said 008 while the sheet held 8. Read the document or the sheet itself.
- On an unattended approval a wrong year went through: the model wrote 2027 for tomorrow, and the card showed it. Read the card.
- Google's own question never appeared: nothing was shared, sent or had guests.

Still open:

- Google over MCP: a repeating event, a document with several tabs, a shared document, and Google's question.

- Telegram: a group, a person who blocked the bot, a channel where the bot is not an administrator, and a token replaced in @BotFather while it is connected were not tried.
- Cancel an event with a guest: does the guest get the email? (The run invited nobody.)
- Disconnect the last Google app: is the access gone from the Google account?
- Slack: does a person's connect with only user scopes leave a bot in the workspace? After a disconnect, is the app gone from the person's authorised apps? (The run could not tell: the bot was installed too.) A direct message to someone else, a private channel, a second member and a guest were not tried.
- Notion: is the connection still listed in Notion's own settings after a disconnect? (Its consent page still had the shared pages ticked.)

What the run found and what was changed: docs/TOOL_PATTERNS.md 211 to 215. "Not withdrawn" below: the account is gone here, and the access at Google stays for the other apps.

| App | Connect | Read | Write | Disconnect (revoke) | Run on, by | Notes |
|---|---|---|---|---|---|---|
| Gmail | yes | yes | send, reply, draft, label | not run | 2026-12-27, dev stack | sent only to the account itself |
| Google Drive | yes | find, read, recent | folder, text file | not run | 2026-12-27, dev stack | sharing was tried only on a file it must refuse |
| Google Sheets | yes | yes | create, add rows, change a cell | not run | 2026-12-27, dev stack | |
| Google Docs | yes | yes | create, add text | yes, not withdrawn | 2026-12-27, dev stack | reconnected from the card in the conversation |
| Google Calendar | yes | events, free time | create, change, cancel | not run | 2026-12-27, dev stack | no guest was invited |
| The five Google apps over MCP | as above | yes, all | draft, label, event (create, change), folder, text file, document, text added, spreadsheet | not run | 2026-12-28, dev stack | what stays on REST was used for cancelling, adding rows and changing cells |
| Notion | yes | search, page, database | page, row, add text | yes | 2026-12-27, dev stack | reconnected with one more page, and again after the disconnect |
| Slack (as the person) | yes | search, list | channel, thread, direct message | yes | 2026-12-28, dev stack | the direct message went to the account itself; reconnected from the card in the conversation |
| Slack bot | yes | list, read a channel | channel, thread | yes | 2026-12-28, dev stack | invited again after the reconnect |
| Telegram | yes | the bot, a chat | message, silent post | yes, not withdrawn | 2026-12-28, dev stack | the token still works until it is replaced in @BotFather |
| X | | | | | | |
| Facebook Page | yes | posts, comments | post, answer a comment | yes | 2026-12-29, dev stack | through Facebook Login for Business; a cancelled consent too. One Page was shared, so picking one of several was not run, nor a post with a link |

## 5. Lifting the package into another project

V2 above is the check. What another project supplies is listed in [data-model.md](data-model.md#the-packages-host-seam-connected_appshost) (a connection source, a flow store, an identity, settings); the HTTP side is [contracts/http-api.md](contracts/http-api.md); the web screens are `web/src/features/apps/`, pointed at that contract. The package's own README carries the wiring example once it exists (delivery PR 1 in plan.md).
