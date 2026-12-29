# Quickstart: Validate Autonomous Mode, Connectors and Slack Approvals

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Contracts**: [contracts/](./contracts/)

**Status**: Retrospective, written 2026-12-27. **Activate the venv**: `source .venv/bin/activate`.

## Tier 1: hermetic

```bash
pytest -q tests/agent/graph/test_autonomy.py tests/agent/test_autonomous_never_connected_apps.py                    # part 1
pytest -q tests/agent/runtime/test_connectors.py tests/adapters/inbound/api/test_connectors_endpoint.py \
  tests/adapters/outbound/postgres/test_connectors_sql.py tests/adapters/inbound/channels/slack \
  tests/adapters/outbound/redis/test_approval_hints.py tests/agent/runtime/test_approval_hints.py \
  tests/adapters/inbound/workers/test_approval_hints_from_worker.py                                                  # parts 2 and 3
```

**Expected** (observed 2026-12-27): `19 passed`, then `180 passed`.

| Requirement | Evidence |
|---|---|
| FR-001 to FR-006, SC-001, SC-002 | `tests/agent/graph/test_autonomy.py` |
| 029-FR-001 to 029-FR-007 | the three connector test files above |
| 030-FR-001, 030-FR-006, 030-FR-007 a click | `slack/test_approvals.py`, `slack/test_bot.py` |
| 030-FR-002 linking | `slack/test_link.py` |
| 030-FR-003 the signature | `slack/test_signature.py`, `slack/test_server.py` |
| 030-FR-004 through the door | `tests/adapters/inbound/channels/test_channels_use_the_door.py` |
| 030-FR-005 hints | the three hint test files above |

## Tier 2: real services (Docker)

`tests/integration/test_autonomy_real_postgres.py`: the decision on the real checkpointer. There is **no** integration test for the connectors' table.

## Tier 3: manual

**Autonomous mode.** Set `AUTO_APPROVE_TOOLS=add_ticket_comment` for the API and the workers and restart both. In the support agent, turn the switch on and ask for a comment on a ticket: no card, and the step says "without
asking". Ask for a web search first, then a comment: the card is back. Not verified when it was written: no run against a real model, a real browser or a live stack.

**Connectors.** Open Slack notices, add a Slack incoming webhook, send a test, then escalate a ticket and approve it.

### Setup for approving from Slack

In the Slack app: bot token scope `chat:write`; the slash command `/agent` with the request URL `<SLACK_PUBLIC_URL>/slack/commands`; Interactivity on, with `<SLACK_PUBLIC_URL>/slack/interactivity`; the Messages tab of App Home on. Then `SLACK_BOT_TOKEN`, `SLACK_SIGNING_SECRET`, `SLACK_TEAM_ID`, `SLACK_TENANT`, `SLACK_PUBLIC_URL` and `SLACK_LINK_KEY` (a Fernet key), `AUTH_MODE=identity`, and `make front-door-bootstrap ARGS="--slack-link-url <SLACK_PUBLIC_URL>"`. In development Slack reaches the bot through a public tunnel. `.env.example` has each setting.

Then start the bot (`make slack-up`), run `/agent login`, and let a turn pause.

### Not verified

None of this was run against a real Slack workspace, a real Casdoor refresh, or built containers. It was exercised against fakes and the hermetic suite.
- **Slack's signing of a button click** is assumed to be the same v0 signature as a slash command. Slack's signature page does not list interactivity payloads, so this is the first thing to check.
- **Slack's retries** of an interactivity request are not documented there; a retried click is harmless here (the claim and `approval_id`), but it was not seen.
- **Whether a direct message needs the Messages tab of App Home** is not confirmed.
- **Refresh-token rotation** against the real authorization server (a link refreshes into a token each time) was not measured.
- **The `/agent login` ephemeral button** depends on how the Slack client renders it.

## Troubleshooting

| You see | It means |
|---|---|
| no switch in the page | the runtime card lists no automatic tool for this domain |
| a card although the switch is on | an outward call earlier in the conversation, the cap, or another call in the batch that must ask |
| `/agent` says the app did not respond | Slack cannot reach `SLACK_PUBLIC_URL`, or the signature was refused; see `channel_slack_request_total` |
| no message for a pause | the person is not linked, or the hint was lost: `/agent approvals` |
