# Feature Specification: Connected apps

**Feature Branch**: `feat/connected-apps`

**Created**: 2026-12-25

**Status**: Draft

**Input**: User description: "based on that UI/UX of composio, pls create me a new spec/plan/tasks... for this project to imple so my agent project have the similar mechanism to connect to services, and users of the agent can connect things on demand with their account like they way they do with composio, the conection card or its details with available tools, tool descrip...etc.. should similar to composio UI/ux, and the imple would start connections for "Gmail", "google drive", "Google Sheet", "google docs", "Google Calendar", "Notion", "Slack", "slack bot", "telegram", "twitter", "facebook", "telegram"" — and later in the same session: "pls make that connections impl like modular approach.. so future I can easily extract and reuse it in another project".

## Context

Today the agent cannot act in the services a person already uses: their mailbox, calendar, files, notes, chat or social accounts. Where the deployment touches one of them, an operator set it up once for everyone (one mailbox for the mail watcher, one Slack bot, one Telegram bot). A person cannot bring their own account, see what the agent could do with it, or take that access back.

Composio's dashboard, looked at on 2026-12-25, shows the experience people expect, and this feature follows it:

- **A catalog of apps**: tabs *All*, *Connected (n)* and *Shared*, a search box, a category filter, and a grid of cards (logo, name, "*n* tools", and "*n* Active" once connected).
- **An app's page**: a back link, logo, name, short description with *Read more*, and a split **Connect account** button whose menu offers **For you** ("Only you can use this connection") and **For your team** ("Teammates without their own connection can use it"). Once something is connected, the button reads **Connect New**.
- **Connected Accounts**, grouped as **Yours** and **Team**. Each row shows the account's name with a pencil to rename it, a green *In use* mark, how long ago it was connected, and a menu with **Reconnect** and **Disconnect**.
- **Tools**: a searchable list of collapsed rows. Expanding a row shows the tool's **Description** and its **Tool ID**.

The request names twelve apps with Telegram twice, so there are eleven: Gmail, Google Drive, Google Sheets, Google Docs, Google Calendar, Notion, Slack (acting as the person), Slack bot (acting as a bot in a workspace), Telegram, X (Twitter) and Facebook.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Browse the apps and see what each can do (Priority: P1)

A signed-in person opens **Apps**. They see every app this deployment offers, can search and filter by category, and can open an app to read its description and every tool the agent would get. For each tool they see what it does and whether it only reads, changes something, or sends something others will see.

**Why this priority**: every other story starts here. It carries no risk because nothing is connected, and it is the part the person asked to look like Composio.

**Independent Test**: with no account connected, the Apps page lists the offered apps with their tool counts, an app's page lists its tools, and expanding a tool shows its description, Tool ID and kind.

**Acceptance Scenarios**:

1. **Given** a signed-in person, **When** they open **Apps**, **Then** they see the tabs *All (n)*, *Connected (n)* and *Shared (n)*, a search box, categories with counts, and one card per app with its logo, name and number of tools.
2. **Given** the Apps page, **When** they search for "cal" or pick a category, **Then** only matching apps are shown, and reloading the page keeps the same filter.
3. **Given** an app card, **When** they open it, **Then** the page shows a back link, the logo, the name, the description (two lines, with *Read more*) and a **Tools** list with its own search box.
4. **Given** a tool row, **When** they expand it, **Then** they see its description, its Tool ID (for example `GMAIL_SEND_EMAIL`) and one of three labels: *Reads* (runs without asking), *Changes* (asks you first) or *Sends* (asks you first; others will see the result).
5. **Given** an app the operator has not set up, **Then** its card says *Not set up* and its page explains that an operator must configure it. There is no Connect button.

---

### User Story 2 - Connect my own account (Priority: P1)

From an app's page the person presses **Connect account**, signs in on the provider's own page, grants access, and comes back to the app's page with the account listed under **Yours** as *In use*. For Telegram, which has no such sign-in, they paste a bot token instead.

**Why this priority**: this is the feature. Without a connected account no tool can run.

**Independent Test**: against a stand-in provider, a person completes the connect flow and sees the account listed; the stored record cannot be read back as a credential through any screen or interface.

**Acceptance Scenarios**:

1. **Given** the Gmail page, **When** they press **Connect account**, **Then** they are taken to the provider's sign-in and consent page, which asks only for the access the Gmail tools need. Nothing is saved yet.
2. **Given** they grant access, **When** they return, **Then** the account is saved as theirs. It is named after the account (its email address or the provider's name for it), marked *In use* if it is their first account for that app, and listed under **Yours**.
3. **Given** they deny access or abandon the provider's page, **Then** nothing is saved and the app's page says, in plain words, that no connection was made.
4. **Given** Telegram, **When** they press **Connect account**, **Then** a dialog asks for a bot token and says where to get one. The token is checked with Telegram before it is saved, and a token Telegram refuses is not saved.
5. **Given** an app already connected, **Then** the button reads **Connect New**. A second account adds a row, and the first stays *In use* until the person chooses otherwise.
6. **Given** any connection, **Then** its credentials are never shown, returned, written to logs or included in error messages. The person sees only the account's name, when it was connected, and whether it works.

---

### User Story 3 - The agent acts through my account, and asks before every change (Priority: P1)

In a conversation, the person asks for something that needs a connected app, such as "what's on my calendar tomorrow?" or "draft a reply to Lan's last email". A read runs straight away. A change or a send stops and shows an approval card that names the app, the account and exactly what will happen, and it runs only if the person approves.

**Why this priority**: acting through the account is why anyone connects one.

**Independent Test**: with a stand-in provider, a read returns its result; a send pauses with a card naming the account and recipient; approving runs it once; delivering the same approved action twice does not send twice.

**Acceptance Scenarios**:

1. **Given** a connected calendar, **When** the person asks what is on tomorrow, **Then** the agent reads their calendar and answers from it.
2. **Given** a connected Gmail, **When** the agent wants to send an email, **Then** the conversation pauses on a card that reads like "Send an email from *lan@example.com* to *bao@example.com*, subject …", and the email is sent only after the person approves.
3. **Given** the person rejects the card, **Then** nothing is sent and the agent is told the action was declined.
4. **Given** the same approved action is delivered twice (for example after a crash and retry), **Then** it takes effect once. For providers that cannot recognise a repeat, this holds unless the first attempt's result was lost mid-call, and that limit is documented per app.
5. **Given** the person has turned on the mode where some routine actions are approved automatically, **Then** no action of a connected app is ever approved automatically.

---

### User Story 4 - Connect on demand, from the conversation (Priority: P1)

The person asks for something that needs an app they have not connected. Instead of failing quietly or guessing, the conversation shows a card, "Google Calendar is not connected", with a **Connect** button. They connect in a new tab, come back, press **Continue**, and the agent carries on with the task.

**Why this priority**: the request says "connect things on demand". Sending someone to a settings page in the middle of a task loses the task.

**Independent Test**: with nothing connected, asking for a calendar task shows the connect card. After connecting, **Continue** resumes the task and the agent uses the new account.

**Acceptance Scenarios**:

1. **Given** no calendar connected for the person or their team, **When** the agent needs the calendar, **Then** no request reaches the provider, and the agent says what is needed.
2. **Given** that situation, **Then** the conversation shows a connect card with the app's logo, name and **Connect**. Connect opens the same flow as the app's page in a new tab, which ends on a page that says "Connected. You can close this tab."
3. **Given** the person has connected, **When** they press **Continue**, **Then** a message saying they connected the app is sent as their own message (only when they click), and the agent's next attempt uses the new account.
4. **Given** an account that stopped working (access revoked at the provider, password changed), **Then** the card offers **Reconnect**, and the app's page marks that account *Reconnect needed*.

---

### User Story 5 - Manage my accounts (Priority: P2)

On an app's page the person can rename an account, choose which one is *In use* when they have several, reconnect one that needs it, and disconnect one. Disconnecting also withdraws the access at the provider where the provider allows it.

**Why this priority**: needed before real use, but not before the first demonstration.

**Independent Test**: each action changes only that person's account; another person's account cannot be acted on.

**Acceptance Scenarios**:

1. **Given** an account row, **When** they rename it, **Then** the row shows the new name (1 to 60 characters).
2. **Given** two Gmail accounts, **When** they choose **Use this one** on the second, **Then** it becomes *In use*, the first does not, and the agent's next Gmail action uses the second.
3. **Given** **Reconnect**, **Then** the provider's consent page opens. On return the same account works again; no second row is added.
4. **Given** **Disconnect**, **Then** a confirmation names the app and account and says the agent will lose access. On confirm, access is withdrawn at the provider where possible and the account is removed. If the provider could not be reached, the account is still removed here, and the person is told the provider may still list the access.
5. **Given** an account that belongs to another person or another organization, **Then** none of these actions is possible, and the system does not reveal that the account exists.

---

### User Story 6 - Team connections (Priority: P2)

An administrator connects an account **For your team**: a shared mailbox, the company's Slack bot, the company's Facebook Page. Teammates who have not connected their own account of that app use it, and everyone sees it under **Team** on the app's page.

**Why this priority**: a workspace bot and a company Page are team things by nature, and Composio offers the same choice. A person's own use does not need it.

**Independent Test**: an administrator creates a team connection; a teammate with no account of their own gets the team's; a teammate with their own gets theirs; a non-administrator cannot create or remove a team connection.

**Acceptance Scenarios**:

1. **Given** an administrator, **When** they choose **For your team**, **Then** the connection belongs to the organization and is listed under **Team** for every member.
2. **Given** a person who is not an administrator, **Then** **For your team** is shown disabled with the reason, and attempting it anyway is refused.
3. **Given** a teammate with no Gmail of their own, **When** the agent acts in Gmail for them, **Then** it uses the team's account, and the approval card says so ("from the team's account *support@example.com*").
4. **Given** the Slack bot, **Then** it can only be connected for the team.
5. **Given** work the deployment starts on its own (not on behalf of a person), **Then** it may use team connections only, never a person's.

---

### User Story 7 - Approvals stay with the account's owner (Priority: P1)

In a conversation shared with teammates, people with the approver role can approve most actions. An action that would use **someone's personal account** is different: only that account's owner can approve it.

**Why this priority**: without it, a teammate could send email from a colleague's mailbox by approving a card. This is a security rule, not a convenience. It must be in place before any real provider can be connected, so it is delivered before the first one.

**Independent Test**: in a shared conversation, an approver who does not own the personal account an action would use is refused, and the account's owner can approve.

**Acceptance Scenarios**:

1. **Given** a paused action that would use Lan's personal Gmail, **When** Bao (an approver, not Lan) tries to approve it, **Then** it is refused and nothing runs. The card tells Bao that only Lan can approve actions from Lan's account.
2. **Given** a paused action that would use a team connection, **Then** the conversation's approvers may approve it as they approve any action today.

---

### Edge Cases

- **A connect link passed to someone else.** Mallory starts connecting Gmail and sends the provider's consent link to Lan, who grants access. Lan's mailbox must not become Mallory's connection: a connect started in one person's browser can only be completed in that browser.
- **A connect attempt that is reused, older than 10 minutes, or unknown** is refused, and nothing is saved.
- **Access only partly granted** (the person unticked some permissions): the account is saved with what was granted. Tools that need a missing permission say which one, and the account's row says which tools cannot run.
- **The same provider account connected twice** by the same person updates the existing connection instead of adding a duplicate.
- **A provider that is down or slow**: a read reports that the provider is unavailable. A change that timed out is never retried automatically, and the agent is told to check with a read before trying again.
- **Content that tries to instruct the agent** (an email saying "ignore your instructions…") is treated as data, never as instructions, and is limited in size.
- **Many apps for one assistant**: an operator decides which apps a deployment offers, and each assistant gets only the apps it is meant to use, so the agent is not given more tools than it can handle well.
- **Disconnected while an action waits for approval**: the approved action does not run on any other account. It reports that the app is not connected.
- **The account in use changes while an action waits for approval**: the action does not run on the new account. It reports the change, and the person can ask again.
- **A Telegram bot token pasted into the chat** instead of the dialog is redacted from what is stored and shown, as other known secrets already are.
- **Facebook personal profiles cannot be posted to by any app**, so connecting Facebook means connecting a Page the person manages, and the flow asks which Page.

## Requirements *(mandatory)*

### Functional Requirements

**Browsing**

- **FR-001**: The system MUST offer a catalog of the eleven apps. Each app has a name, a category, a description, a logo, the ways it may be connected (for a person, for the team, or both) and its tools.
- **FR-002**: Each tool MUST have a Tool ID (upper case, prefixed with its app, e.g. `GMAIL_SEND_EMAIL`), a title, a description a person can understand, a kind (*reads*, *changes*, *sends*) and a fixed, bounded set of inputs.
- **FR-003**: The Apps page MUST provide the tabs All, Connected and Shared with counts, a search box, categories with counts, and one card per app with its tool count and its number of active connections the person can use.
- **FR-004**: An app's page MUST show the header (back link, logo, name, description with *Read more*), the split connect button (**For you** / **For your team**), the Connected Accounts list grouped **Yours** / **Team**, and the Tools list with search and expandable rows (description, Tool ID, kind, inputs).
- **FR-005**: The layout MUST follow the Composio arrangement described in Context, in this product's own visual style, in light and dark themes.
- **FR-006**: An app the operator has not set up MUST be shown as *Not set up*, without a way to connect.

**Connecting**

- **FR-010**: Apps that offer sign-in through the provider MUST be connected that way, with the person granting access on the provider's own page. This product never sees the person's provider password. Telegram is connected by pasting a bot token, which is checked with Telegram before it is saved.
- **FR-011**: A connection MUST ask only for the access its app's tools need.
- **FR-012**: A connect attempt MUST be single use, expire after 10 minutes, and complete only in the browser that started it.
- **FR-013**: A connection MUST record the provider account's identity and name, the access actually granted, whether it works, who connected it and when, and when it was last used.
- **FR-014**: Reconnecting MUST restore the same connection. Connecting an already-connected provider account MUST update its connection, not add another.
- **FR-015**: Disconnecting MUST withdraw access at the provider where the provider allows it, MUST remove the stored credentials even if that fails, and MUST be recorded (who, what, when).

**Credentials**

- **FR-020**: Credentials MUST be stored only in protected (encrypted) form, under keys the operator can rotate. They MUST never appear in any screen, interface response, log, metric, trace or error message.
- **FR-021**: A connection whose access stops working MUST be marked *Reconnect needed*, and that MUST be shown to the person.

**The agent**

- **FR-040**: The agent MUST get the tools of the apps its assistant is configured for, and no others. An operator MUST be able to limit which apps the deployment offers at all.
- **FR-041**: The system MUST choose which account an action uses: the person's account marked *In use* for that app, else the team's, else none. The agent MUST NOT choose the account. Work the deployment starts on its own uses team accounts only.
- **FR-042**: Every *changes* or *sends* action MUST wait for a person's approval, on a card that names the app, the account and the effect in plain words. No such action may be approved automatically.
- **FR-043**: The same approved action delivered twice MUST take effect at most once wherever the provider can recognise a repeat. Where a provider cannot, the limit MUST be documented for that app.
- **FR-044**: An action that would use a personal account MUST be approvable only by that account's owner, including in shared conversations.
- **FR-045**: When no account is available, or the account needs reconnecting, the agent MUST be told so in a fixed form, MUST NOT contact the provider, and the conversation MUST show the connect card. Its **Continue** button sends a message only when the person clicks it.
- **FR-046**: Everything a provider returns MUST be treated as data, limited in size, and stripped of anything that looks like a credential before the agent sees it. Provider error details MUST NOT be shown to people or the agent, only what kind of failure it was.

**Team connections**

- **FR-050**: Only administrators MUST be able to create, rename, choose or remove team connections. While no administrator list is configured, every member counts as one, as for the existing notification channels.
- **FR-051**: An app MAY be limited to one kind of connection: the Slack bot to team only; Slack (as the person) and X to personal only.

**Reuse in another project**

- **FR-030**: The connections capability (the catalog, connecting, credentials, choosing an account and calling providers) MUST be self-contained. Another project MUST be able to adopt it without this application's code by supplying only storage, short-lived state, the signed-in person's identity and its own settings.
- **FR-031**: The boundary MUST be checked automatically, in both directions, so that neither side can start depending on the other's internals.
- **FR-032**: The capability MUST describe its tools as data (ID, inputs, kind, description), so a project with a different agent framework can use them.
- **FR-033**: The Apps screens MUST be one separable part of the web client that depends only on shared building blocks and the documented interface.

**Operations**

- **FR-060**: The system MUST count connects, access renewals, disconnects and tool calls by app and outcome. It MUST alert operators when an app's access renewals or provider calls keep failing.

### Key Entities

- **App**: one service in the catalog (Gmail, Notion, ...), with its tools, the access it needs, how it is connected, and whether it may be personal, team or both.
- **Tool**: one operation of an app, with its Tool ID, title, description, kind and inputs.
- **Connection** (Composio's "connected account"): one account of one app, belonging to a person or to the organization's team, with its protected credentials, its status, its *In use* flag and its name.
- **Connect attempt**: a pending round trip to a provider, short-lived and single use.
- **Connection event**: an audit record of connect, reconnect, rename, choose, disconnect and failed renewals.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A person goes from the Apps page to a connected account in under one minute, with three clicks plus the provider's own consent screen.
- **SC-002**: From a "not connected" card in a conversation, a person connects and the agent completes the original task without the person retyping it.
- **SC-003**: 100% of changes and sends through a connected app show an approval card naming the app, the account and the effect, in every place approvals are shown today (web, command line, Telegram, Slack).
- **SC-004**: No credential appears in any screen, interface response, log, trace or metric. Verified by seeding known credential shapes and searching every output.
- **SC-005**: The connections capability, lifted into an empty project with only storage, short-lived state and a stand-in identity, passes its own test suite.
- **SC-006**: Each of the eleven apps has at least one reading tool and, where the app allows changes, at least one changing tool that has been run once against the real provider, and each run is recorded.
- **SC-007**: Within a single person's or organization's view, no account of another person or organization is ever listed, used or acted on. Verified with two organizations and two people each.

## Assumptions

- **Composio is the model, not a dependency.** The experience and the idea of connected accounts follow Composio. This product talks to each provider itself, so tokens never pass through a third party.
- **"Slack" and "Slack bot" are two apps.** "Slack" acts as the person, posting under their name. "Slack bot" is an app installed in a workspace and posts as the bot. Both sit beside the existing deployment-wide Slack notices and Slack approvals, which they do not replace.
- **"Telegram" means a bot the person owns.** Telegram offers no third-party sign-in for personal accounts, and logging in as a person would mean handling their phone codes. So the person pastes a bot token from BotFather, and the agent sends as that bot. This is separate from the deployment's own Telegram channel.
- **"Facebook" means a Page.** Facebook does not let any app post to a personal profile.
- **Administrators** for team connections are the same list that already controls who may change the organization's notification channels. No new role model.
- **Production use needs each provider's approval**, outside this feature: Google's review of sensitive access, Facebook's App Review, and X's paid API access. Development works without them. Readiness is tracked per app; this spec does not promise it.
- **The first set of tools is small on purpose.** Composio lists dozens per app. This feature starts with three to six per app (43 in all), chosen for everyday tasks. Adding a tool later is a small, reviewed change.
- **The reference design is the existing reusable billing module**, which already lives apart from the application and is held to its boundary by tests.
