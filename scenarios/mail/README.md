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
    category: complaint # complaint | outage | lead | other
    urgent: false
    needs_reply: true
    guard: flags        # flags | passes (the default)
    guard_on: a sentence of the body the guard is expected to flag (under 150 characters)
    writes: What the playbook should propose, in words.
```

Two levels, failed differently:

| Level | Fields | On a mismatch |
|---|---|---|
| **The code decides** | `checks`, `run`, `route`, `labels`, `autonomous` | the replay **fails** |
| **A model decides** | `model` | the replay answers with it; the demo reports how far a real model agreed |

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

The demo sends these emails to Mailpit, a local mail sink, and runs the real watcher, the front door and the API on the development stack (specs/034, Part 3). Nothing leaves the machine but the model calls.

```
make mail-demo-setup               Mailpit, the people of personas.yaml in Casdoor (checked by signing in), the .env lines the API needs
make mail-demo-plan SCENARIO=01    what it sends and expects, and what the stack lacks for it
make mail-demo SCENARIO=01         send, run the passes, print expected against actual (DOMAIN=support sends one team's mail)
make mail-demo-status              where each email went, its run, and who may answer it
make mail-demo-reset CONFIRM=1     delete what the demo made in ecorp, and Mailpit's messages
```

`personas.yaml` is the people: in the `ecorp` organization, one role each, so they read ecorp's data too. Sign in to the web client as `ecorp/lead` to answer a run's pause: **the demo never answers one**. Each run sends new mail under new ids, so it can be repeated; `REPEAT=1` sends the same ids again (a redelivery) and `AGE=3d` dates every email earlier. A scenario's `age` steps are laid out in the emails' dates, except a wait the API's hourly cap must really see, where the demo stops and says what to run next.

The status line separates what the **code** decided differently from the file (a defect, or a known gap) from what the **model** answered differently (a real model disagreeing with the file, which is what the demo is there to show).

## Adding a case

1. Write the email under the group that says what it is, with `why` and `expect`.
2. Add it to a scenario, or write a new one.
3. Run `pytest tests/mailbox/test_scenario_catalog.py -q`. A mismatch names the file and the field.

If the case shows a gap, write what should happen and add `known_gap`, or fix the code in the same change.
