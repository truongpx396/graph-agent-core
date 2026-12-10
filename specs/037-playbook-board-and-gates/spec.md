# Feature Specification: a playbook board that tells the truth, a verdict that gates the writes, and scenarios that can be checked

**Branch**: `feat/playbook-board-and-gates` | **Date**: 2026-12-10 | **Status**: built in one change; see "Not verified"

**Constitution**: 5.1.0 (Principle II: a gate only ever removes a call, what passes still waits for a person; Principle VI: the board shows tool names and bounded subjects, never what a sender wrote).

## Why

A `mail-incident-report` run on the dev stack (2026-12-10) read well on the page and was wrong underneath. A customer's engineer reported 502s from our checkout API. The run:

1. **Took the sender's own company for a vendor** and read a status page that was not the vendor's own (a sample page of an unrelated name).
2. **Wrote "Verdict: Unconfirmed"** and then **logged incident #12 and posted to `ops-alerts`** in the same answer, which its own playbook forbids ("an incident only for a confirmed verdict").
3. **Showed a board of ten steps** where five read "Done: a tool it names ran" (1, 4, 5, 6, 8) and five "Not tracked". Step 8 was "done" because `post_to_team_channel` ran, though the step was about a verdict the run had just said it did not have. Step 6 was "done" because *a* page was read, not the right one.

The user asked what defines the board, whether it is good enough, and how a professional team would do it. The answer had three parts, and this change builds all three:

- **A board must say what it knows and no more.** "Done" was a claim about *intent* the app cannot see. What it can see is which tools ran, with what subject.
- **A rule that must hold is code.** The playbook is prose to a small model. "Never log an unconfirmed report" was a request, and a person's approval card was the only thing between it and the incident log.
- **A scenario that cannot fail is documentation.** `writes:` in the scenario files was prose the demo never read. One promised an incident the playbook forbids, for as long as it had existed.

## What it is

| Part | What | Pattern |
|---|---|---|
| **1. The board** | Per tool: `ran`, `waiting`, `declined`, `todo`, with a count. Per step: the calls that ran with their subjects (up to six). A step can say, in the skill's own frontmatter, **when** it applies (`when: {6: "only when the report blames a vendor of ours"}`); a conditional step that did not run is not a skipped step. The wording is "A tool it names ran", never "Done". | CHANNEL 176 (and 166) |
| **2. The verdict gate** | `record_verdict` (read-only) records one of five verdicts. A domain declares `PlaybookGate`s; the tool-batch guard refuses a batch that holds `log_incident` or `post_to_team_channel` until a *confirmed* verdict is on record, **before** a person sees it. | GRAPH 174 |
| **3. The claim guard** | `ToolDisplay.claims`: how an answer says it did a write. A final answer that says it when no call of that tool ran in the conversation is sent back (`claimed_unrun`), and replaced if it repeats. | GRAPH 175 |
| **4. Checkable scenarios** | `model.calls: {must, never, order}` in a scenario file. The demo reads the run's answer trail and says which differ. Four scenarios that contradicted their playbook are corrected. | ENGINEERING 177 |
| **5. The playbook's wording** | The sender's own company is not a vendor; the status page must be on the vendor's own domain (otherwise say none was found); the verdict is a step of its own. | (skill text) |

## Decisions, and what was rejected

| Question | Chosen | Rejected, and why |
|---|---|---|
| How a rule is enforced | A `PlaybookGate` the batch guard asks, before the approval | A line in the prompt: it was there and was talked past. A check at the approval card: a person is already looking at it, and a card does not show the reasoning |
| What the gate reads | The arguments of a call that **ran** (not declined, refused or failed) | The model's prose: "Unconfirmed" was on the page and the write came anyway |
| Can the gate know the verdict is true | **No**, and it says so | Claiming it does. What it removes is the *quiet* way to be wrong: a write needs an explicit, visible, recorded claim first, and the board lists it |
| Where the verdict lives | A read-only tool `record_verdict` with a closed enum | A new graph state field: a domain may not import the graph, and a tool needs no state to be read back from the conversation |
| Who may declare a gate | The domain (`AgentManifest.playbook_gates`), naming a playbook that exists (a test) | A table in the graph: it would hold a domain's playbook names |
| What a gate may do | Only refuse a call | Approve one. A gate that could approve would be a second path around Principle II |
| Conditional steps | A `when:` map in the SKILL.md frontmatter, step number to words | Guessing from the text ("only when ..."): fragile, and not shown to a person |
| What "done" means | Per tool: `ran`, plus the calls that ran and what each was about | A step-level "done": it counted *any one* of a step's tools, so a step with two tools was done after one |
| Claim detection | Regexes per tool, per clause, skipping reports of someone else's action ("the sender says they opened a ticket"), refusals, plans and conditions | A model call: slow, metered, and one more thing to be wrong. A miss costs nothing (today's answer stands) |
| Scenario expectations | Data (`calls`) beside the prose | Parsing `writes:`: prose is for people |

## The rules (Constitution check)

- **II (approval).** A gate refuses; it never approves. `log_incident` and `post_to_team_channel` are the same `mutating`/`outward` tools as before and wait for an approver after a confirmed verdict. `record_verdict` is `read_only` because it writes nothing outside the conversation; it is on the ops allow-list and nowhere else.
- **III (typed tools).** `record_verdict` has an `args_schema` with the verdict as a `Literal` and a non-blank evidence string (its length is not capped: nothing reads it back except the model and the trace, and it is not on the board).
- **IV (exactly once).** Unchanged: no new write tool.
- **V (bounded).** The board shows at most six calls per step; subjects are the existing bounded, scrubbed ones. Two counters: `agent_playbook_gate_total{playbook}` and `agent_claimed_unrun_total`.
- **VI (untrusted content).** The board shows a tool's label and the subject its display chose (never a note's or a mail's body); the verdict's evidence is not shown on the board. A claim check reads the model's answer, not a sender's text.
- **VII (tests).** See "Held by" in each pattern.

## Not built

- **The approval card does not show the verdict.** The board and the gate cover it; the card would need a field a call does not carry.
- **The board does not check order.** Order is a scenario's `calls.order`, checked by the demo, not a rule at run time.
- **A write that waits is invisible to the demo's `calls`** (a step is written when a call ends).
- **Gates for the other playbooks.** Only `mail-incident-report` has one. The lead playbook's "no handoff without a qualified lead" and the complaint playbook's rules are prose still.
- **The board reads the skill from disk now**, not the text the model loaded, so a deploy while a run waits can change its steps.

## Not verified

- **`make prompt-check` after the change**: see the pull request for the run's result. It judges the first decision of a turn only; the verdict step, the gate and the claim check act later in a turn and were measured by no model run.
- **No live run of the incident playbook with a real model since the playbook's wording changed.** The gate and the claim check are tested with scripted models and by building the real graph; whether a small model records a verdict at the right step is unmeasured.
- **Nothing was opened in a browser.** The board is tested in jsdom (a new test and the changed button name); `Steps.tsx` was not looked at.
- **The claim check is regex-crude.** It can miss a phrasing and it can flag a recollection after `/compact` of a write that ran earlier in a conversation (what ran is read from the messages that remain).

## Rollout

Nothing to configure. A deployment that has the incident playbook gets the gate with the new build; a run already paused keeps its card, and its later batch is judged by the new rule. `agent_playbook_gate_total` rising for one playbook says the model keeps proposing what its rules forbid.

## Size

One change by the requester's choice, above the 1,000-line ceiling of CLAUDE.md (about 1,400 hand-written lines before this document, 786 of them tests; `openapi.json` and the generated web types are another 143). The commits are an order to read in: (1) the board, API 4.23.0 and the web client; (2) the gate, `record_verdict` and the claim guard; (3) the scenarios' `calls`, the playbook's wording; (4) this spec and the patterns.
