# Research: Autonomous Mode, Slack Notices and Approving from Slack

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md)

**Status**: Retrospective, written 2026-12-27 from the specs, the plan and PRs #338, #353 and #358. Where no rejected alternative was recorded, the entry says so.

## Part 1: autonomous mode (028)

### R1. How can a write run without a person at all?

**Decision**: a tool runs unasked only when its domain lists it in code, the operator names it, and the person asked for the mode on that message. **Alternatives considered**: automate nothing (leaves the clicks); one
switch that bypasses approvals (exposes every outward tool to a planted instruction); a classifier for each call (not deterministic, and it reads the same hostile text).
**Evidence**: `plan.md`, "Complexity Tracking".

### R2. Where is the decision made?

**Decision**: when the model asks for the calls, checkpointed with them; the gate only reads it. **Rationale**: the gate runs again from its first line on a resume, so a gate that decided could turn a "rejected" into an
"approved" after a deploy. **Evidence**: `plan.md`, "How a call is decided".

### R3. What ends the mode?

**Decision**: any `outward` call, for the rest of the conversation. **Accepted**: what a read brings in does not end it. **Evidence**: `spec.md`, "Accepted risks".

### R4. Which tools qualify?

**Decision**: two. The table in `spec.md`, "Which tools are listed", gives the reason for each tool that does not.

## Part 2: connectors (029)

### 029-R1. An incoming webhook or a bot token?

**Decision**: an incoming webhook, which a person can make alone and which can only post. **Consequence**: it cannot receive a click, so approving needed part 3. **Evidence**: `plan.md`, "What part 3 needed from Slack".

### 029-R2. How is the server kept from calling any address a person types?

**Decision**: only `https://hooks.slack.com/(services|workflows|triggers)/...`, matched whole, no redirect. **Evidence**: PR #353; `app/agent/runtime/connectors.py`.

### 029-R3. Is the credential encrypted?

**Decision**: no; the app had no key management. It is write-only through the API instead. Disclosed as a gap. **Evidence**: `postgres-init/29-notification-connectors.sql`.

## Part 3: approving from Slack (030)

### 030-R1. HTTP requests or Socket Mode?

**Decision**: Slack's signed HTTP requests. **Alternatives considered**: Socket Mode, which needs no public address; recorded as a possible second transport. **Evidence**: `spec.md`, "Gaps".

### 030-R2. How does the bot learn that a pause exists?

**Decision**: the worker that ended the turn leaves a hint with ids only; the bot then reads the pause as the person. **Alternatives considered**: polling for every linked person. **Trade**: a hint can be lost, so
`/agent approvals` asks. **Evidence**: `app/ports/outbound/approval_hints.py`.

### 030-R3. Which button rules?

**Decision**: Telegram's ([specs/020](../020-channels-behind-front-door/contracts/telegram-bot.md)), with one difference: the conversation began elsewhere, so the bot never cancels it. **Evidence**: `app/adapters/inbound/channels/slack/approvals.py`.

### 030-R4. What is assumed about Slack and not seen?

See [quickstart.md](quickstart.md), "Not verified": first of all, that a button click is signed like a slash command.
