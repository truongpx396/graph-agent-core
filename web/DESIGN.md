# Web client design rules

For anyone, person or agent, changing the UI. `src/test/design.test.ts` holds the first two rules of each section it can; the rest are for review.

**The server states facts, the page renders them.** A tool's label, tier and effect, whether it can be undone, an error's kind and a turn's usage all
arrive on the stream (`openapi.json`). The page never reads a tool's arguments to guess a name or a risk, and renders only documented events: one it
does not know is ignored, and `shared/api/contract.test.ts` fails when the contract gains one.

## Colour

- Only the tokens in `app/styles.css` (`bg-elevated`, `text-muted`, `border-line`, `text-danger`, ...). No hex, no `rgb()`, no Tailwind palette name.
- Colour never carries meaning alone: a state also has words or an icon.
- Every text colour reads at 4.5 to 1 or better on every surface it is put on, in both themes (WCAG AA). `design.test.ts` works it out from the tokens.
- `danger` is for something that failed. A refusal is not a failure.

## Status words

| State | Words | Looks |
|---|---|---|
| queued | `Working` | muted, shimmer |
| working | `Working`, `Rewriting the answer…`, `Summarizing older messages` | muted, shimmer |
| waiting for a worker (10 s) | `Waiting to start` | muted, still |
| waiting for the person | `Waiting for your approval` and the card above the composer | muted, still |
| blocked | what the rule is, then who can change it | neutral ink, lock |
| failed | what happened, then what to do | danger |
| lost | what is gone, then what to do | neutral ink |
| done | steps fold to `Worked for 8 s · 3 steps` | muted |

## Tool calls and approvals

- Never put a tool's identifier or raw JSON on screen. The one exception is the card's **Technical details**, closed by default.
- A call without a server label is "A step"; a pause without items is "Run an action". Say less, never the identifier.
- A step the agent recovers from stays neutral.
- An approval is only ever the person's action. The card does not take the focus, and its keys (⏎ approve, esc decline) work only while it has it:
  a global Enter would approve a write for someone typing. Every answer names the pause it was shown (`approval_id`).
- A step reads: the server's label, then its `subject` (what the call is about). The page never takes either from the arguments.
- A specialist's steps are nested under the call that asked for them, by `parent_call_id`, never matched by name.
- A step's icon is its tier, by shape. Handing work to a specialist has its own (a robot): drawn like the others, never an emoji.
- The one control that makes a turn less strict is **Autonomous**. It appears only where the server lists something to automate, is off until
  switched on, is never saved, and goes off with the conversation. It names what will run without asking before the message is sent, the
  message says it was sent that way, and every step that ran unasked says so, on the folded line too.
- A browser notification is for a new approval while the tab is hidden, asked for by a click, and shows the title only.
- Say an answer took effect only once the stream goes on. A refused or failed answer reads the pause again and shows the card.
- Show no control the server cannot honour: no "edit", no "always allow".

## Rating an answer

- Thumbs sit under an answer the server has named, never under one still streaming. A pressed thumb is filled, not only coloured.
- A thumb is pressed for what the server accepted: one that could not be saved goes back, with a line saying so.
- Thumbs down saves at once and offers a comment. Pressing the chosen thumb again opens the comment and sends nothing, so an earlier comment is not wiped.

## Context

- A ring beside the composer's pills shows how much of the context window the conversation takes, with the figure in words. A click opens the parts.
- It shows only what the server counted. It is absent until the conversation has something to count, and a part not yet known reads `unknown`.
- What the conversation has **used** (tokens, cost, calls) is a total, kept in its own part of the panel and never mixed into the size. The page adds up no
  totals of its own: a sum over what one tab has seen starts again on reload and reads like the size.
- The figures are estimates and say so.

## Text

- An answer is the size of a book's text (16px) and stands in a quiet box with its sources: a faint fill, a thin line, its square corner on the agent's side. The person's own message has the accent's tint and its square corner on theirs. The steps stay above the box, the thumbs and the usage line below it.
- Nothing is smaller than 12px (`design.test.ts`). Small text is for facts beside a title, never for what has to be read.
- A page's name is in the bar above it, not in the page. A part's name is a `label`, in sentence case: no capitals, no letter spacing.
- A row leads with what a person knows it by: a run by the subject of its mail, not by its playbook. A playbook is named in words
  ("Incident report"); its name on disk and its reference stay in the tooltip.
- A border or a filled shape is for what can be pressed, or for a state. A fact (which agent, which domain, how long ago) is plain text.
- The words of the code stay out of the page: the picker says **Agent**, not domain; the page for Slack channels is **Slack notices**.

## Layout

- Three parts, always in the same places: where to go (the navigation, on every page), which conversation (its column, on the chat), and the work, under one bar that names it.
- Work to do is a page with its count in the navigation. News is behind the bell at the end of the bar. What a pipeline started is not among a person's conversations: System runs is a page laid out as the chat is, its list in the same column.
- Knowledge is laid out the same way: its pages in a column, the open one beside it as an article. Reading comes first, for an editor too; what changes a page is behind **Edit**.
- The navigation groups the pages by what a person comes for, and each page has an icon. A new page joins a group; it does not get a place of its own.
  What belongs to the person or to no conversation (uploading documents, the theme, the account) is at its foot.
- Folded to icons, everything keeps its name (`title`, `sr-only`) and its count, which stands under the icon and not over it (beside it, on the bell), and no button goes away. The two choices, folded and conversations put away, are remembered.
- The middle column is the conversation: its title, its transcript, its pause and the composer. What most messages do not need (an image, the questions
  to try) is behind one button beside the message box, not a row of its own.
- A page says its name once.
- One breakpoint, `phone:` and `desk:` (`app/styles.css`). On a phone the navigation and the conversations are one drawer, a pop-up is a sheet along
  the bottom, what is pressed often is 44px high, a field's text is 16px (iOS zooms into a smaller one), and nothing depends on hover.
- The focus follows what covers the page: into the drawer, and back to its button. A touch screen's composer does not take the focus by itself, since
  that opens the keyboard over the answer.
- A box that scrolls is `relative`. A screen-reader label (`sr-only`) is `position: absolute`: with no positioned box around it, it stretches the
  whole page.

## Numbers

- Unknown is not zero: `tokens unknown`, `cost unknown`.
- Machine values (model, tokens, cost, durations) are small, muted and monospaced.

## Copy

- Sentence case. Buttons start with a verb: Approve, Decline, Retry, Upload.
- One word per thing: **conversation** (not session, not chat).
- No descriptive subtitles; if an explanation is needed once, it is a `title`.
- An error says what happened and what to do. Words written for an operator are replaced (`features/chat/model/notice.ts`).
- No developer notes, pattern numbers or file names.

## States

Every area that reads data has four: loading (a skeleton, not "Loading…"), empty (what to do next), failed (`Couldn't load … · Retry`) and, for a
live turn, disconnected (`Reconnecting… picks up where it left off`).
Signed out is not a failure: say to sign in, read nothing, and offer no Retry.

## Domains

Which domains exist, their names and what they are for come from `GET /v1/runtime`. The page names none. A domain's dot is decoration beside its name.

## Motion

Only what is in progress moves. `prefers-reduced-motion` stops all of it.
