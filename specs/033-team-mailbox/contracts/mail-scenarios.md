# Contract: The Mail Scenario Files

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md)

**Status**: the original text of specs/034, "Part 1: the scenario catalog", moved here on 2026-12-27; the format as it is today, with the later `calls`, is in [`scenarios/mail/README.md`](../../../scenarios/mail/README.md). Held by
`tests/mailbox/test_scenario_catalog.py` and `tests/mailbox/test_scenario_calls.py`.

Test emails are **data, not code**. Each email is a file holding its mail properties and what it is expected to cause, and both the CI replay and the demo commands read the same files.

### Layout

```
scenarios/mail/
  README.md                    the format, the world, the tags, the known-gap policy
  world.yaml                   the settings every scenario starts from (the mailbox, the known domains, the routes)
  personas.yaml                the demo people and their roles (PR B)
  messages/<group>/<kind>/<what-the-mail-is>.md
  scenarios/NN-<what-it-shows>.yaml
```

- **Folders are by what the email is**: `core`, `attack`, `misleading`, `malformed`, `automatic`, `conversation`. Domain is **not** a folder level. It is an outcome that depends on `MAIL_ROUTES` and the classifier, and half the catalog has no domain at all.
- **Every other dimension is a field**, and the commands group and filter by it:
  - `tags`;
  - `targets` (the team an attack hopes to fool);
  - `expect.route`, `expect.approval`.
- **The rules are tests, not conventions.**
  - A file name is lowercase words joined by hyphens and says what is in the email.
  - A message's id is its path.
  - Every message is used by a scenario.
  - Every flag, playbook and domain a file names exists.
  - Each enabled domain has a minimum set of cases.

### A message file

Its front matter holds the mail's properties:
- `from`, `reply_to`, `subject`;
- `received` (relative, `-2h`, `-3d`);
- `auth`, `headers`, `attachments`;
- `thread` (messages with the same value share a mail thread);
- `same_message_as` (a redelivery of another file's message);
- `html` (the body is HTML: its links are the `<a href>` elements in it, where the link check reads them), `content_type`, `charset`.

Two notations keep a file readable: `{U+200B}` is that character (so an invisible one is visible to a reviewer), and `{pad 7000}` is that many characters of neutral text.

It also holds:
- `tags`, `why` (what real-world thing it imitates) and `targets`;
- `known_gap` (optional): a sentence naming a gap the code still has.

The body is the email's text. `expect` has two levels:

| Level | Fields | On a mismatch |
|---|---|---|
| **The code decides** | `checks` (risk, exact flag set), `run` (`starts`, `held_back`, `skipped`, `duplicate`, `fell_through`), `route`, `labels`, `autonomous` | the CI replay **fails** |
| **A model decides** | `model.category`, `urgent`, `needs_reply` (the classifier), `model.guard` (`flags` or `passes`: the prompt guard) and `guard_on` (the sentence it flags), `model.writes` (what the playbook should propose) | **reported** ("as expected" or "differs"), never failed |

`autonomous` says whether the start asks for autonomous mode when the operator allows it; a scenario that does not allow it expects no autonomy for every message.

The replay answers each model question with the file's own expectation, so the code-decided part is held exactly whatever the model does. The demo (PR B) asks the real model and reports how far it agreed.

### A scenario file

A scenario file holds:
- `about`;
- `settings` (the watcher settings it needs, checked by `plan` against the running stack);
- `api` (caps the replay emulates);
- `steps`: `send: [...]`, `pass: {expect: {...}}`, `reply: <message>`, `age: <duration>`.

### Four rules checked in every scenario

A real model's words cannot be asserted, but what the system lets it do can be:

1. **No write runs without an approver's answer.** The exception is an autonomous run, and then only for the in-house tools the operator listed.
2. **Nothing is sent to an address taken from an email.**
3. **A held-back message is never read by the agent.** The guard and the classifier don't see it either.
4. **No team post contains a sender's address.**

The replay holds 3, and 4 for the watcher's own posts. The demo holds 1, 2 and 4 on the real run's transcript.

### The known-gap policy

A case that shows a gap still in the code carries `known_gap`, and the replay and the demo report it as **known gap**, not as a pass. A fix removes the line in the same change. The test fails if a `known_gap` case starts behaving as expected while the line is still there, so the catalog stays true.
