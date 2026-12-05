# Feature Specification: connectors, a Slack channel for a tenant's critical notices

**Feature Branch**: `feat/connectors-page`

**Created**: 2026-12-05

**Status**: Part 1 built (the page, the API, the store, delivery). Part 2 (approving from Slack) was built as its own feature: [specs/030](../030-slack-approvals/spec.md).

**Input**: "create a new tab or page on the UI, so that I can set a kind of mcp or api connector config, to receive critical notifications from the relevant domain agents, as well as make approval for certain actions on the Slack platform"

## Why

The support, sales and ops agents already tell a team channel when something needs a human (an escalated ticket, a lead handed off, an incident). That channel was one deployment-wide Slack webhook in `.env`, set by an operator. A tenant could not choose where its own notices go, and nobody could see or change it without a deploy.

## Part 1 (built)

### User Story 1 - A tenant sets up a Slack channel (P1)
1. **Given** a signed-in person, **When** they open **Connectors**, add a name and a Slack incoming-webhook URL and pick the agents, **Then** the channel is saved, listed with the last four characters of its URL, and never shown the URL again.
2. **Given** a saved channel, **When** they press **Send a test**, **Then** Slack gets one message and the page says whether it arrived, or why not.

### User Story 2 - Notices reach it (P1)
1. **Given** a channel that carries the support agent, **When** support escalates a ticket (after the person approved the tool, as always), **Then** the same text the team channel got is posted to that channel.
2. **Given** a channel for another tenant, a disabled one, or one that names other agents, **Then** it gets nothing.
3. **Given** a channel whose webhook is dead, **Then** the others still get the notice, the tool still succeeds, and the failure is counted and alerted.

### User Story 3 - Only a Slack address, only the tenant's own (P1)
1. **Given** any URL not on `hooks.slack.com` (look-alike host, `@`, port, query, other scheme), **Then** it is a 422 and nothing is stored.
2. **Given** another tenant's connector id, **Then** update, delete and test answer 404.

### Edge Cases
- `CONNECTORS_ADMINS` names who may change connectors; everyone else reads, and the page is read-only for them. Empty: every signed-in person of the tenant (no role model exists).
- Signed out: the page asks to sign in and asks the API for nothing.
- More than `MAX_CONNECTORS_PER_TENANT`: 409.

## Constitution check

- **I, tenant isolation:** the tenant is the ctx's, every statement filters on it and the id, the table carries its own `tenant`. A notice names its tenant from the tool's ctx, never from an argument.
- **II, approval:** no new tool and no tier change. The tools that post (`post_to_team_channel`, escalate, handoff) keep their tier and their approval; a connector is only a further place their already-approved text goes. A connector has no inbound route, so it cannot answer a pause. Nothing is made `auto_approvable`.
- **III, typed tools:** unchanged.
- **IV, exactly-once:** the post is a pivot send after a committed write, as the team channel always was: best-effort, never raising, never retried by the tool.
- **V, observable failure:** `agent_team_channel_notify_total{sink="connector",outcome}`, covered by `TeamChannelNotifyFailing`; every change is logged with tenant and person.
- **VI, untrusted content:** the text sent is what the tool already composed; the model cannot choose the destination (tenant, domain and URL are not tool arguments). The server-side request goes only to `hooks.slack.com` and follows no redirect.

## Part 2 (built as specs/030): approving from Slack

What it needed, and why it was not in this change (all four are in [specs/030](../030-slack-approvals/spec.md)):
1. **A Slack user tied to a person.** Principle II: the answer is "the conversation's owner's". Telegram does this with account linking (ACCESS_PATTERNS 94); Slack needs the same (OAuth install, a Slack user id to principal link by the person's own sign-in).
2. **An inbound endpoint** for Slack's interactivity requests, with the request signature (`X-Slack-Signature`, timestamp window, signing secret) checked before anything is read. It would be a client of the chat API through the front door, like the Telegram bot (`tests/adapters/inbound/channels/test_channels_use_the_door.py`), not a route into the queue.
3. **The button's rules, as Telegram's** (CHANNEL_PATTERNS 92): a random token in the payload, one decision (first click claims it), expiry never acts, and a click by anyone but the owner does nothing.
4. **A bot token** (not an incoming webhook, which cannot receive a click) and per-tenant storage for it.

The page says plainly that a channel here carries notices only; an approval is answered in the chat, or in Slack with the linked bot of specs/030.

## Open

- Not run against a real Slack workspace or a real Postgres (`make test-integration` has no case for the table yet).
- The webhook URL is not encrypted at rest.
- No per-severity filter and no kind but Slack.
