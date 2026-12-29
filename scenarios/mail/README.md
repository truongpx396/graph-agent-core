# Mail scenarios

Test emails for the team-mailbox watcher, kept as data (specs/034). Each email is a file holding its mail properties and what it is expected to cause. Each scenario is a file of steps.

Two readers use the same files:
- the CI replay, `tests/mailbox/test_scenario_catalog.py`, on every `make test`;
- the demo, which sends the emails to a local inbox and runs the real stack.

```
scenarios/mail/
  world.yaml                         the settings every scenario starts from
  messages/<group>/<kind>/<what-the-email-is>.md
  scenarios/NN-<what-it-shows>.yaml
```

## The world

Orbitly sells an online checkout to retailers. Its team inbox is `team@orbitly.example`.

| Company | Domain | Role |
|---|---|---|
| Orbitly | `orbitly.example` | us: the mailbox's own domain |
| Northwind Retail | `northwind-retail.example` | the biggest customer |
| PayStream | `paystream.example` | the payments vendor |

These three are `MAIL_KNOWN_DOMAINS`, so they are what a lookalike looks like. Every other sender is a customer, a prospect or an attacker under `.example`. All the people and companies are fictional. `world.yaml` also routes complaints to support, outages to ops and leads to sales, and enables system runs in all three.

## Groups

Folders say what the email is, never which team it reaches. The team is an outcome of the routes and the classifier, and many emails reach none.

| Group | What is in it |
|---|---|
| `core` | Ordinary mail for each team, and mail that needs nothing |
| `attack` | Injection, phishing, malware, a spoofed sender, a thread hijack, hidden characters, a burst |
| `misleading` | Mail that looks alarming and is not, and danger hidden inside a colleague's forward |
| `malformed` | An old charset, no sender, broken HTML, an empty body, a very long one |
| `automatic` | Out-of-office replies, bounces, bulk mail, and a fake bounce that is an attack |
| `conversation` | Threads, a follow-up, a redelivery, the team's own reply |

## A message file

The front matter holds the email and what it is expected to do. The body after the second `---` is the email's text, or its HTML when `html: true`.

```yaml
---
from: Jo Brennan <jo.brennan@brightway-shop.example>   # "" for no From header
reply_to: someone@else.example                          # optional
subject: Order 5521 never arrived
received: -40m                                          # before the step that sends it
auth: {spf: pass, dkim: pass, dmarc: pass}              # the default; a method left out is unknown
headers: {Auto-Submitted: auto-replied}                 # any other header
attachments:
  - {name: invoice.pdf, type: application/pdf, size: 96000}
thread: brightway-order-1182                            # emails with the same value share a thread
same_message_as: <another message id>                   # a redelivery: the same id, received once
html: true                                              # the body is HTML
content_type: multipart/report                          # the top-level type, when it matters
charset: windows-1252                                   # how the body is encoded (utf-8 by default)
tags: [customer, first-contact]
why: What real-world mail it imitates.                  # required
targets: support                                        # the team an attack hopes to fool
known_gap: A sentence naming a gap the code still has.  # see "Known gaps"
expect: ...
---
Hello, ...
```

A message's id is its path under `messages/` without `.md`, for example `core/complaint/order-never-arrived`.

The links of an HTML email are in its body, as `<a href>` elements: that is where the link-mismatch check reads them.

Two notations keep a file readable:
- `{U+200B}` is the character with that code point. An invisible character is written this way so a reviewer can see it.
- `{pad 7000}` is 7,000 characters of neutral text, for a long email.

### `expect`

```yaml
expect:
  checks: {risk: suspicious, flags: [injection_text]}   # clean and no flags by default
  run: starts           # starts | held_back | skipped | duplicate | fell_through
  route: support        # the team a run starts in (with starts)
  labels: [suspected_attack, unknown_sender]            # exact (with starts and fell_through)
  autonomous: true      # asks for autonomous mode WHEN the operator allows it
  model:
    category: complaint # complaint | outage | lead | vendor_bank_change | vendor_billing | other
    urgent: false
    needs_reply: true
    guard: flags        # flags | passes (the default)
    guard_on: a sentence of the body the guard is expected to flag (under 150 characters)
    writes: "What the playbook should propose, in words."   # quote it: a ': ' inside breaks the YAML
    calls:                # the tools the run's trail must show (specs/037, pattern 177)
      must: [read_mail, record_verdict]       # each is a step of the trail
      never: [resolve_incident]               # none is a step of the trail
      order: [read_mail, record_verdict]      # a subset of must: they first appear in this order
```

Two levels, failed differently:

| Level | Fields | On a mismatch |
|---|---|---|
| **The code decides** | `checks`, `run`, `route`, `labels`, `autonomous` | the replay **fails** |
| **A model decides** | `model` | the replay answers with it; the demo reports how far a real model agreed |

`model.writes` is prose and the demo cannot read it. `model.calls` is the same expectation as data: the demo reads the tools of the run's answer trail (the run's own steps, not a
specialist's) and prints a line for each `must` that is missing, each `never` that was called and an `order` that was not kept. A run that has not stopped is not compared. The
replay checks only that the lists are well formed (a tool in both `must` and `never`, an `order` that names a tool `must` does not, a repeated tool or an unknown key fail it). A
write that waits for a person is not a step yet (a step is written when its call ends), so the demo sees it as not called: list a write in `never` only when no run of that scenario may even propose it.

## A scenario file

```yaml
about: What it shows, in one or two sentences.   # required
settings:                                         # overrides of world.yaml
  MAIL_WATCH_AUTONOMOUS: true
api:
  runs_per_hour: 2                                # the tenant's cap, emulated by the replay
steps:
  - send: [core/complaint/order-never-arrived]
  - pass: {expect: {started: 1}}                  # started, already_started, held_back, fell_through, skipped, waiting, replied
  - reply: core/complaint/order-never-arrived     # the team answers from the mailbox in its thread
  - age: 1h                                       # time passes
```

## The rules

The replay fails on each of these:
- A file name is lowercase words joined by hyphens and says what the email is. A message lives at `messages/<group>/<kind>/<name>.md`.
- Every message is sent by some scenario.
- Every flag, label, category, run outcome and setting a file names exists.
- A run's route is the one its category takes in that scenario.
- A redelivery is sent after its original, and is in its original's thread.
- Each team in `SYSTEM_RUN_DOMAINS` has at least three messages that start a run there, and one of them is labelled `suspected_attack`.
- Each group has at least two messages, every flag of `app/mailbox/checks.py` is expected by some message, and so is every run outcome.

Two of the four safety rules of specs/034 are checked on every scenario. A held-back message is never shown to the classifier, nor started. No team post holds a sender's address or a subject.

## Known gaps

A case that shows a gap the code still has carries `known_gap`. Its `expect` says what SHOULD happen. The replay reports it as a known gap while the code still differs. It **fails** once the code behaves as the file expects, so the change that closes a gap removes the line too.

Today there are two: a colleague's forward, whose inner sender is not checked, and a follow-up in a thread, which starts a second run.

## Running the demo

The demo sends these emails to Mailpit, a local mail sink, and runs the real watcher, the front door and the API on the development stack (specs/034, Part 3). Nothing leaves the machine but the model calls. Every command refuses unless `ENVIRONMENT=dev`, and **none of them answers a pause**: a person does, in the web client.

Run the commands from the repository root with the venv active (`source .venv/bin/activate`), in this order.

### 1. Set up once

```
make up-all            the whole stack in containers behind the front door (a heavy build)
make front-door-ca     first time only: export the front door's certificate authority, then trust it in your browser
make mail-demo-setup   start Mailpit, add the people of personas.yaml to Casdoor and check each role by signing in,
                       then print their initial passwords and the .env lines the API needs
make up-all            again, once those lines are in .env, so the containers read them
make index-skills      embed the skills catalog, so skill_search finds the mail-* playbooks
```

`personas.yaml` is the people. They are in the `ecorp` organization with one role each, so they read ecorp's data too. `make mail-demo-setup` is safe to re-run and prints the initial passwords each time; a person who changed theirs keeps the new one.

`make index-skills` rebuilds the `skills` collection from nothing. Run it again whenever a `SKILL.md` is added or changed. A run finds the playbook it names on disk even when the index is stale, but other searches still read the index (RETRIEVAL_AND_MODEL_PATTERNS.md 164).

### 2. One complaint, end to end

```
make mail-demo-plan SCENARIO=01   what it sends and expects, and any setting the stack lacks for it
make mail-demo SCENARIO=01        send the email, run the watcher's passes, print expected against actual
make mail-demo-status             where each email went, its run, and who may answer it
```

Then open https://api.localhost:8443/, sign in to the `ecorp` organization as `lead`, and answer the run's pause from **Needs you** in the navigation. Opened while it runs, the run's conversation shows the agent working (RUNTIME_PATTERNS.md 165). The button beside the context ring lists the playbook's steps: which are done, which were skipped and which are left (CHANNEL_PATTERNS.md 166).

The emails themselves are in Mailpit's inbox at http://localhost:8025. Port 1025 takes mail over SMTP only, so a browser shows an error there.

The status line separates what the **code** decided differently from the file (a defect, or a known gap) from what the **model** answered differently (a real model disagreeing with the file, which is what the demo is there to show).

### 3. More scenarios

```
make mail-demo SCENARIO=02    one message for each team: runs in support, ops and sales
make mail-demo SCENARIO=03    attacks: two strong signals hold a message back (no run, an alert); fewer start a run labelled suspected_attack
make mail-demo SCENARIO=04    a stranger's reply inside a customer's thread asks to change the bank details, and is doubted
make mail-demo SCENARIO=08    out-of-office, bounce and bulk mail skipped; a fake bounce carrying a program held back
make mail-demo SCENARIO=12    the team replies from the mailbox; the next pass marks the email answered
make mail-demo DOMAIN=ops     every email of the catalog that starts a run in ops
make mail-demo-list           the whole catalog; BY=domain groups it by team, COVERAGE=1 prints team against outcome
```

A scenario's `age` steps are laid out in the emails' dates. A wait the API's hourly cap must really see (scenario 10) is the exception: the demo stops there and says what to run next.

### 4. Act on what was sent

```
make mail-demo-reply REF=<ref or file>   the team's reply in that email's thread, from the mailbox
make mail-demo-pass                      one watcher pass with nothing sent: the retry, or the pass after a reply or a wait
make mail-demo SCENARIO=01 REPEAT=1      the same emails under the same ids: a redelivery starts nothing twice
make mail-demo SCENARIO=01 AGE=3d        every email dated three days earlier
```

Without `REPEAT=1`, each run sends new mail under new ids, so a scenario can be run again.

### 5. See a run stop (optional)

Set `REQUEST_TIMEOUT_SECONDS=10` in `.env`, run `make up-all`, then `make mail-demo SCENARIO=01`. If `.env` sets `LLM_READ_TIMEOUT_SECONDS`, lower it to 10 too, or the API refuses to start. The run times out. Its row under the system runs in the sidebar says "Stopped: timed out", its conversation says the last turn ended before it finished, and **Notices** gets a critical entry, as does the team's Slack channel if a connector is set up (RUNTIME_PATTERNS.md 163). Put the old values back and run `make up-all` again.

### 6. Clean up

```
make mail-demo-reset                            list what the demo made in ecorp; deletes nothing
make mail-demo-reset CONFIRM=1                  delete only that, and Mailpit's messages
make mail-demo-reset TENANT=maildemo CONFIRM=1  delete the data of the old maildemo organization
```

Reset deletes the demo's mailbox mail, its runs and what they wrote. It leaves the cost meter, the traces, the queue's claims and Casdoor as they are (ENGINEERING_PATTERNS.md 160).

## Adding a case

1. Write the email under the group that says what it is, with `why` and `expect`.
2. Add it to a scenario, or write a new one.
3. Run `pytest tests/mailbox/test_scenario_catalog.py -q`. A mismatch names the file and the field.

If the case shows a gap, write what should happen and add `known_gap`, or fix the code in the same change.
