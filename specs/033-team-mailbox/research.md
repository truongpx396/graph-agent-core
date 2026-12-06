# Research: what the mailbox rests on, and what could not be checked

## 1. Gmail, from Google's own pages (read 2026-12-07)

- **Reading new mail after a point:** `users.history.list` with `startHistoryId` and `historyTypes=messageAdded`. The id comes from a previous list response (or a message's `historyId`); with no stored id, `users.getProfile` gives the current one. Paging is by `nextPageToken`, and no `nextPageToken` means the response's `historyId` is the next cursor.
- **A lost cursor:** a `startHistoryId` that is invalid or out of the available range answers **404**, and the guide says to run a full sync. A history id is "typically valid for at least a week, but in some rare circumstances may be valid for only a few hours", so the cursor is treated as perishable: on a 404 the watcher lists messages newer than the last one it saw (`messages.list` with `q=after:<epoch>`), and the unique row key makes the overlap harmless.
- **A message:** `users.messages.get` with `format=full` returns `payload.headers` (name/value), nested `payload.parts`, and `body.data` as base64url; an attachment's content is behind an `attachmentId` and is never fetched here.
- **The token:** the standard OAuth refresh grant at `oauth2.googleapis.com/token`, scope `https://www.googleapis.com/auth/gmail.readonly`.
- **What the pages did not say:** the exact text of `Authentication-Results` (the header that carries SPF, DKIM and DMARC verdicts). The parser reads `spf=`, `dkim=` and `dmarc=` tolerantly and treats a missing header as **unknown, not failed**; its real format on a real account was not measured (see the spec's "Not verified").

Sources: Google for Developers, "Method: users.history.list", "Synchronize clients with Gmail", "Method: users.messages.get".

## 2. Why the body is stored

The alternative is that the agent's tool asks Gmail for the body at the time. That puts a mailbox credential in every worker and in the API's environment, and a prompt-injected turn is then one tool bug away from the whole mailbox. Storing a bounded plain-text body puts the credential in one short-lived job and gives the tool a tenant-scoped SQL read. The price is retention: `MAIL_RETENTION_DAYS` and a bounded delete at the end of each pass. Attachments are only named.

## 3. Why a tools-free model call, and what a label set would change

A label set (`POST /v1/decide`, specs/015) embeds the text and picks the nearest of a few reviewed examples' centres. It cannot follow an instruction in the text, which is the property a mail classifier most wants. It also needs a labelled dataset, a calibrated cutoff per serving model, and it reads topics, not "this one is urgent". The model call, with no tool and a closed answer, does both; an attacker who steers it can only change which of three routes the message takes, and each route still ends at the approval gate. The label set is the better *first* line for the category and worth a `make model-eval KIND=classifier` comparison once there are real messages to label; none were available here, and the spec leaves it open instead of guessing.

## 4. Why the watcher signs in each run

specs/032 measured that a client-credentials token and the password grant are both refused at the door, and that only the authorization-code flow with `resource`, and then the refresh grant, carry the right audience and the roles. The first design stored the refresh token and replaced it on each use. `app/adapters/inbound/channels/oauth.py` already does the authorization-code flow **headlessly** for Telegram's development people (`password_sign_in`): it posts the user's credentials where the login page would and exchanges the code. A cron job that runs every few hours needs one token per run, so it signs in once per run and stores nothing. The cost is that a password (the service user's) sits in the job's environment instead of a refresh token; both are a secret whose reach is "start runs in this tenant" (the role holds no approver right, and `runner_is_approver` refuses a role that does). The lockout risk (five wrong passwords) is bounded by never retrying a refused sign-in within a run and by alerting on it.

## 5. What the sources did not say

- Whether Gmail's `Authentication-Results` is present on every received message, and what a forwarded message carries.
- How many messages a busy shared inbox produces per hour; `MAIL_WATCH_MAX_PER_RUN` is a guess.
- Whether a model of the size the dev gateway serves classifies mail reliably; the classifier's closed vocabulary limits what an error costs, and nothing here measures how often it is wrong.
