# Paperclip adapter

Lets a [Paperclip](https://github.com/paperclipai/paperclip) agent be one of graph-agent-core's agents. Paperclip loads it as an external
adapter of type `graph_agent_core`. It reaches this runtime only over HTTP, through the front door, as a
[registered platform](../../docs/INTEGRATION.md#a-platform-with-its-own-users). Design: [specs/027](../../specs/025-agent-runtime-contract/spec.md).

**It has been run against this repository's real front door and API with a stand-in for Paperclip, not against a real Paperclip server.** What it
expects of Paperclip was read from Paperclip's source (commit `bc98abda`) and types (`@paperclipai/adapter-utils` 2026.1106.0).

## Before you install: who can read the key

The adapter signs requests as your Paperclip users and passes their approvals on. The runtime takes your word that a person approved. **Anything
running as the Paperclip server's user can read the key and say so itself**, and Paperclip's local agent runtimes start command line agents as that
user. So either:

- keep such agents off that host (or run them sandboxed or as another user), or
- register with `"approve": false` and set every agent to `approvals: unattended`: no write can then run, whoever holds the key.

## How a run goes

1. A run is for one task and one person, Paperclip's **responsible user**. The agent acts only as them, in a conversation of their own on that task.
2. The task's title, description and new comments are sent as one turn. The answer is posted on the task, which is marked done.
3. A write pauses the turn. A confirmation card appears on the task, addressed to that person, with what each action would do.
4. When **that person** accepts or declines it, Paperclip wakes the task's assignee, and the adapter passes the answer on. Nobody else's answer is
   passed on: not another user's, not one an agent relayed, not one Paperclip made itself.

**Assign the task to the agent.** A card's answer wakes the task's assignee, so an agent that was only mentioned does not hear it.

## Set up

**1. Register Paperclip at the front door.** Make a key, keep the private half on the Paperclip host, and give the operator of this runtime the public
half ([the rules](../../specs/025-agent-runtime-contract/contracts/platform-token.md)):

```bash
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out paperclip.key
openssl pkey -in paperclip.key -pubout -out paperclip.pem
```
```json
{"platforms": [
  {"name": "paperclip", "public_key_file": "paperclip.pem", "tenants": ["north"], "domains": ["support"], "per_minute": 120}
]}
```

**2. Write the adapter's file on the Paperclip host** and name it in `GRAPH_AGENT_CORE_ADAPTER_CONFIG` in the server's environment:

```json
{
  "api_url": "https://agents.example.com",
  "platform": "paperclip",
  "private_key_file": "paperclip.key",
  "companies": {
    "<Paperclip company id>": { "tenant": "north", "domains": ["support"] }
  }
}
```

| Key | Meaning |
|---|---|
| `api_url` | The front door's address. `https`, or `http` to this machine only |
| `audience` | What the front door calls itself (`AUTHLIMIT_AUDIENCE`). Default: `api_url` |
| `platform` | The registration's `name` |
| `private_key_file` | RSA, 2048 bits or more. Relative to this file |
| `companies` | For each Paperclip company: its one `tenant`, and the `domains` its agents may use. A company not listed gets nothing |
| `paperclip_api_url` | Only if the server is not where its own settings say |
| `allow_local_trusted` | See below. Default `false` |

These are here, and not in an agent's settings, so that whoever edits an agent cannot name another company's tenant or send the key's tokens
elsewhere.

Paperclip also needs `PAPERCLIP_AGENT_JWT_SECRET` (or `BETTER_AUTH_SECRET`): the run's token says who the run is for.

**3. Build and install the adapter** (Node 24.11 or later):

```bash
cd integrations/paperclip && npm ci --ignore-scripts && npm run build
```

Then in Paperclip: Settings → Adapters, install from the local path of this directory. Paperclip does not allow external adapters on instances it
manages for you.

**4. Create an agent** of type `graph_agent_core` and press **Test environment**.

| Agent setting | Meaning |
|---|---|
| `domain` | Which agent of the runtime answers. Needed when the company may use several |
| `approvals` | `ask` (default): a card for each pause. `unattended`: everything that needs approval is declined |
| `statusWhenAnswered` | `done` (default), or `leave` |
| `timeoutSec` | When to stop the turn (default 600; the runtime has its own limit, 60 by default) |

If the registration says `"approve": false`, set `approvals` to `unattended`; otherwise a card is shown whose answer the front door refuses.

**Local trusted mode.** Paperclip without sign-in calls whoever reaches it `local-board`, so an approval cannot be tied to a person: the adapter
sends such turns unattended. `allow_local_trusted` turns cards on for a machine only you use.

## What it does not do

- Conversations are one per person, but **answers and cards are on the task**: whoever can read the task reads them, whoever they were for.
- A task holds **one waiting card for each agent**: Paperclip expires the agent's older cards when it makes a new one. If two people's pauses wait on
  one task, the older card returns on that person's next run.
- A comment written while a card waits is not sent. The agent says so.
- If the answer to an approval is lost on the way back, it is not recovered into the task. The write is not repeated; the answer is in the runtime's
  history.
- The agent has none of Paperclip's own tools: it cannot create tasks, hire, or comment during a run. Attachments are not sent.
- Paperclip learns the tokens and cost of finished turns only. What bounds spend is the runtime's caps.
- An approval is as trustworthy as Paperclip's record of who answered. A Paperclip plugin or chat channel that answers for a paired user counts as
  that user.
- Images in an answer are turned into links, so that showing a comment fetches nothing.

## Develop

```bash
npm ci --ignore-scripts && npm test     # type check, build, tests; no services needed
```

The tests replay [the runtime's recorded exchanges](../../tests/contract/recordings/) over a fake that checks every token. Nothing is installed for
running it: `package.json` lists development tools only.
