# Finance: the payment-control agent, in plain words

> This is the front page the `finance-agent` copy of this repository used as its README, kept here as the finance domain's overview. The repository's own
> [README](../README.md) is the front page of the whole runtime; where the finance domain came from, and how it was merged back with its history, is in
> [ORIGIN.md](ORIGIN.md). The commands below run from the repository root.

Checks the payments a bookkeeping firm makes for its clients, every day: before money leaves, at the payment run, and against the bank afterwards.
Code computes every figure, a model explains and proposes, and a person approves every write.

* * *

## 💼 What it does, in plain words

A bookkeeping firm pays vendor bills for its clients. Money goes wrong in three ways: to the **wrong account** (a fake "we changed our bank details" email), **twice**, or with **no proof** anyone checked. This agent sits in front of the payment and works across what the firm already has: the client's **bills** (an export from QuickBooks or Xero), the **vendor list**, the vendors' **emails** and the **bank statement**.

It is a control around the payment, not a month-end close or reconciliation tool. **Before** the money leaves it stops what it can (a held vendor, a screened payment run); **after**, it checks, monitors and traces what actually went out. Matching a bank line to a bill is only how that after-check finds a payment made twice, short or outside any run.

```mermaid
flowchart LR
  subgraph IN["What the firm already has"]
    M["Vendor emails<br/>(shared mailbox, read-only)"]
    V["Vendor list: names, phones,<br/>last-paid accounts"]
    B["Bills and credit notes<br/>(the ERP's export)"]
    S["Bank statement<br/>(MT940, camt.053, CSV)"]
  end
  subgraph AG["The agent: an event starts it, a person approves every write"]
    A1["An email says: we changed our bank<br/>playbook mail-vendor-bank-change<br/>+ vendor-change-investigator"]
    A2["A person asks for a payment run,<br/>or a batch arrives: screen it,<br/>then prepare_payment_run"]
    A3["A statement lands, and every night<br/>playbook daily-bank-check<br/>+ exception-investigator"]
  end
  K[("Its own ledger, per client<br/>holds, recorded callbacks, payment runs<br/>and the account each asked for,<br/>vendor phone history, rows it could not read<br/>Figures are never stored, code recomputes them")]
  subgraph OUT["What the firm gets"]
    O1["A hold on a fake bank change,<br/>lifted only after a recorded call<br/>and a second person"]
    O2["A bank file of clean payments only<br/>(SEPA or NACHA), uploaded by a person"]
    O3["A bill entered twice,<br/>an invoice paid twice"]
    O4["A payment outside every run,<br/>or sent to another account"]
    O5["The daily worklist, and a critical alert<br/>when a phone changed before the bank details"]
    O6["An evidence page per hold"]
  end
  M --> A1
  V --> A1
  V --> A2
  B --> A2
  B --> A3
  S --> A3
  A1 <--> K
  A2 <--> K
  A3 <--> K
  A1 --> O1
  A1 --> O5
  A2 --> O2
  A3 --> O3
  A3 --> O4
  A3 --> O5
  K --> O6
```

| When | What comes in | What the agent does | What comes out |
|---|---|---|---|
| **Any time** | A vendor emails "our bank account has changed" | Holds that vendor's unpaid bills and lists the phone numbers the firm had *before* the email, so a person can call the vendor on one of those | A hold, then a recorded call, then a release by a second person |
| **Payment day** | The bills and vendor list, and a request: "prepare the payment run for everything due by 15 December" | Leaves out held and already-paid bills, checks each payment against the books and the vendor's last-paid account, and writes the rest as one bank file | A **bank file** (SEPA or NACHA). A person uploads it to the bank and the client's signatory approves it there. Nothing is sent from here |
| **A day or two later, and every night** | The **bank statement**: what really left the account | Traces each payment out to the run that asked for it and the account it asked for, and matches bank lines to bills | A **worklist**: paid, part-paid, paid twice, paid outside any run, sent to another account, or left for a person |
| **Whenever asked** | "Show me the record for this hold" | Assembles it from what was recorded | An **evidence page** (or CSV): the email and when it arrived, who phoned which number and what the vendor said, who lifted the hold and why |

Everything arrives as files a person drops in a folder, plus a read-only mailbox. There is no live QuickBooks or bank connection yet.

**What a firm gets**

- **The wrong-account payment is stopped, not only flagged.** Lifting a hold takes a recorded call to a number the firm already had, and a second person.
- **Payment day is cross-checked by code.** Books, vendor list, open holds and last-paid accounts are checked together, and the bank file holds only the payments that passed.
- **One daily list for what a bookkeeper watches:** what is on hold and why, what was paid twice, what left the bank that no run asked for, what nobody could place.
- **Proof for the managing partner or an insurer,** per hold, assembled from the records and not signed.

**Two words that mean different things here.** A **payment run** is one batch of vendor payments paid together. A person asks for it when they pay (weekly is common, the firm decides) and it becomes one bank file. A **run of the agent** is one automatic session started by an event (an email, a statement, the nightly check): it reads and proposes, and pays nothing.

## 🚀 Quickstart and demo

The one-page brief is [docs/BRIEF.md](BRIEF.md). The demo, step by step (what to run or type, what for, what to expect), is [docs/DEMO.md](DEMO.md); what has and has not been checked, and the data's planted problems, are in [docs/DEMO_REFERENCE.md](DEMO_REFERENCE.md).

**Needs:** Docker with Compose, Python 3.13, `openssl`, a free [Google AI Studio key](https://aistudio.google.com/app/apikey), and a native [Ollama](https://ollama.com) with `ollama pull nomic-embed-text` (the documents' vectors; the *Optional* box says how to use Google's instead). From a new machine to the finance agent, in order:

**1. Python environment.** The make targets call `python`, so activate the venv in every new terminal.

```bash
python3.13 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
cp .env.example .env
```

**2. Fill `.env`.** `.env.example` already holds every default; set only these.

```bash
GOOGLE_API_KEY=                      # aistudio.google.com/app/apikey: Create API key. Free tier: sample data only
CRAWL4AI_API_TOKEN=                  # you make it: openssl rand -hex 32 (the page reader the agent's web tool uses)
SERPER_API_KEY=                      # optional, serper.dev/api-keys (free credits): the agent's web search, and each search waits for approval
LANGFUSE_PUBLIC_KEY=                 # step 4
LANGFUSE_SECRET_KEY=                 # step 4

ENABLED_DOMAINS=finance              # show only Finance / Payment control
MAIL_WATCH_TENANT=ecorp              # the tenant the demo's people, files and mail belong to; it also starts the finance jobs
SYSTEM_RUN_DOMAINS=finance           # a mail or a bank check may start a run here...
SYSTEM_RUN_ROLES=system-runner       # ...started by the mail watcher's account
SHARED_SESSION_APPROVER_ROLES=team-approver   # who answers a team run's pause (user `lead`)
SHARED_SESSION_READER_ROLES=team-reader       # who may only read it
FINANCE_PAYER_NAME="Orbitly"         # the payment run's payer, and the account each currency is paid from
FINANCE_PAYER_ACCOUNTS=EUR=DE02120300000000202051
FINANCE_DROP_CURRENCY=EUR            # the demo's bill files: euros, written 1.240,00 and 20.11.2026
FINANCE_DROP_FORMAT=de
HINTS_ENABLED=true                   # an open page learns a turn started, so it stops polling
```

One value per line: a trailing comma or space becomes part of the value. Models, spend limits and a capped key are in the *Optional* box after step 6.

**3. Start everything.**

```bash
make up-all     # the stack behind the front door, observability, Caddy's CA, Mailpit, and the finance jobs
```

`make obs-down` and `make obs-up` stop and start observability alone.

**4. Langfuse keys.** Open http://localhost:3000, sign up (the first account is yours), create an organization and a project, then *Settings, API Keys, Create*. Put the two keys in `.env` and run `make up-all` again.

**5. Trust the certificate, then sign in.** The front door uses Caddy's own local CA, so the browser warns until it trusts it.

```bash
make front-door-trust   # macOS (asks for sudo) or Windows in Git Bash (as administrator); Linux prints the commands
make demo-users         # every sign-in: organization, user, role, initial password
make finance-jobs-login # the service account's login into .env, and the finance jobs started with it
```

`make finance-jobs-login` puts the service account's login into `.env` (`MAIL_WATCH_USERNAME`, `MAIL_WATCH_PASSWORD`: the setup made them, and the password is kept only in Casdoor's init file under `~/.cache/graph-agent-core-front-door/`) line by line, never printing the password, and starts the finance jobs with it. Without it a dropped statement is still read and told, but the bank check it should start is not started, and the team channel says so. Re-run it any time; `ARGS=--dry-run` says what it would change.

Quit the browser completely and open it again, then go to https://api.localhost:8443/, click *Sign in* and type the organization `ecorp`. Firefox keeps its own store: import `~/.cache/graph-agent-core-front-door/caddy-root.crt` there. A new machine, or a recreated Caddy volume, makes a new CA. To undo the trust, delete the certificate "Caddy Local Authority" in Keychain Access (macOS) or `certmgr.msc` (Windows).

| User | Role | Does |
|---|---|---|
| `ethan` | none | chats with the agent and approves what the agent proposes in their own chat |
| `lead` | `team-approver` | answers the pauses of runs the mail watcher or the daily check starts; the second person for a release |
| `reader`, `outsider` | `team-reader`, none | read a team run; are refused it |

**6. Load the demo's books.**

```bash
make ingest              # the firm's documents the agent searches
make index-skills        # the playbooks the agent searches by what a person asks ("give me the worklist" finds daily-bank-check)
make finance-reset       # the demo client's books: vendors and bills dropped, read by the jobs container (about ten seconds), then each vendor's last-paid account
```

That is the setup. Sign in as `ethan` at https://api.localhost:8443/, open *Finance / Payment control* and follow [docs/DEMO.md](DEMO.md) from step 1b: each step says what to run or type, what for, and what to expect. The demo's files carry the problems in [the data section](#-the-data-its-problems-and-how-they-are-handled) below.

`make finance-reset` is also the way back: from any step it clears the ledger, the conversations, the notices, the demo's mail and the drop folder, and loads the books again, so the next walk starts where this one did (`ARGS=--dry-run` counts first). Without the jobs and the mail, `make finance-load TENANT=ecorp` loads a seeded month straight into the ledger.

<details>
<summary><b>Optional: models, spend limits, a capped key</b></summary>

*Spend limits.* Raise them if you hit one (defaults: 100000 tokens and $2 a turn, $200 a tenant a day, no monthly cap):

```bash
MAX_TOKENS_PER_TURN=200000
MAX_COST_USD_PER_TURN=10
MAX_COST_USD_PER_TENANT_PER_DAY=2500
MAX_COST_USD_PER_TENANT_PER_MONTH=50000
MAX_COST_USD_PER_PRINCIPAL_PER_DAY=1000
MAX_COST_USD_PER_PRINCIPAL_PER_MONTH=10000
```

*Models.* Every call goes through the LiteLLM gateway ([deploy/dev/litellm-config.yaml](../deploy/dev/litellm-config.yaml)), and one `GOOGLE_API_KEY` serves all of them:

| Alias | Gemini model | Use |
|---|---|---|
| `chat` | `gemini-3.5-flash-lite` | every turn |
| `chat-medium` | `gemini-3-flash-preview` | the router's middle tier; unused until `MEDIUM_CHAT_MODEL` is set |
| `chat-strong` | `gemini-4-hydrogen` | leave unused (`STRONG_CHAT_MODEL` empty): it answered 4 of 6 calls when measured, and the config says so |
| `embed` | `nomic-embed-text` on a local [Ollama](https://ollama.com) (`ollama pull nomic-embed-text`) | the documents' vectors |

To embed with Google instead and leave Ollama out, replace the `embed` entry's `model:` with `gemini/gemini-embedding-001`, its `api_key:` with `os.environ/GOOGLE_API_KEY`, and drop its `api_base:`. A collection records its model and vector size (3072 here, 768 for nomic), so choose before `make ingest`; an existing stack needs `make reembed COLLECTION_NAME=docs`. Not yet judged on this project's documents: `make model-eval KIND=embedding` does.

*A capped key for the app.* The dev master key works as it is. To give the app its own key with a budget above the sum of every tenant's monthly cap, run this after step 3, then put the key it prints in `LITELLM_APP_KEY` and `OPENAI_API_KEY`:

```bash
export LITELLM_MASTER_KEY=sk-anything
make litellm-key ARGS="create --max-budget 60000 --budget-duration 30d"
make litellm-key ARGS="person-budget set --max-budget 1000 --budget-duration 1d"   # the default cap per person
make litellm-key ARGS="person-budget info"
```

</details>

**Where to look.** Logs, metrics and traces are in Grafana (`admin` / `admin`, skip the password change); `make up-all` starts them.

| What | Where | Sign in |
|---|---|---|
| The agent | https://api.localhost:8443/ | `make demo-users` |
| Logs, one request or thread | [Grafana logs](http://localhost:3300/d/agent-core-logs/agent-core-logs?from=now-6h&to=now&refresh=30s) | Grafana |
| Metrics | [Grafana overview](http://localhost:3300/d/agent-core-overview/agent-core-overview?from=now-6h&to=now&refresh=30s) | Grafana |
| Traces | [Grafana Explore, Tempo](http://localhost:3300/explore?schemaVersion=1&panes=%7B%22a%22%3A%7B%22datasource%22%3A%22tempo%22%2C%22queries%22%3A%5B%7B%22refId%22%3A%22A%22%2C%22datasource%22%3A%7B%22type%22%3A%22tempo%22%2C%22uid%22%3A%22tempo%22%7D%2C%22queryType%22%3A%22traceql%22%7D%5D%2C%22range%22%3A%7B%22from%22%3A%22now-1h%22%2C%22to%22%3A%22now%22%7D%7D%7D) | Grafana |
| Alerts | http://localhost:9090/alerts | none |
| What the model saw, per turn | http://localhost:3000 (Langfuse) | your account, step 4 |
| Models, keys, spend | http://localhost:4000/ui (LiteLLM) | `admin` / `admin123`; master key `sk-anything` |
| Vectors | http://localhost:6333/dashboard (Qdrant) | none |
| The drop folder | http://localhost:9001/rustfs/console/ (RustFS, bucket `ingest-uploads`) | `minioadmin` / `minioadmin` |
| The demo's mail | http://localhost:8025 (Mailpit) | none |

Dev defaults, for a laptop only. `make finance-jobs-login` sets the finance jobs container's service-account login (step 5); the other example domains' mail scenarios may add their own "Add to .env" hints, which the finance demo does not need.

**Your own files, or running from source.** `make up` also adds the `fin_*` tables to an existing database (`make appdata-migrate` does only that). Without the app's containers: `AGENT_WORKER_DOMAINS=finance make agent-worker`, then `make web-build && make serve` (http://localhost:8000) or `AGENT_DOMAIN=finance make chat`. With no services at all, `pytest tests/domains/finance/test_the_demo_story.py -q` runs the whole story through the real use cases, and `python -m scripts.tools.finance_sample` scores the rules on a seeded month.

| Command | What it does |
|---|---|
| `make finance-load TENANT=ecorp` | Adds the seeded month to that tenant's ledger, deleting nothing (`ARGS=--replace` swaps it) |
| `make finance-invoices ARGS="--check --invoices bills.csv --currency USD --format us"` | Says what the ERP's bills hold, with no database. Drop `--check`, add `--tenant ecorp` to load them (`--vendors` adds the vendor list) |
| `make finance-statement ARGS="--check nov.sta"` | Says whether a bank statement foots; stores nothing. Drop `--check`, add `--tenant ecorp` to import it |
| `make finance-screen ARGS="--tenant ecorp check batch.csv"` | Screens a payment file (CSV or pain.001) before it goes to the bank; writes nothing, exit 1 when not safe |
| `make finance-batch ARGS="batch.csv --by maya --dry-run"` | The same, for the team: keeps the batch, tells Slack and the web client, starts the screening run (drop `--dry-run`) |
| `make finance-check ARGS=--dry-run` | What the daily bank check would start (needs the mail watcher's service account, and `SYSTEM_RUN_DOMAINS` naming finance) |
| `make finance-export ARGS="holds --tenant ecorp"` | The open holds as CSV, for a payables system that is not this one |
| `make finance-year ARGS=--synthetic` | The one-year accuracy test on a made-up year. On your own: `ARGS="--statements *.sta *.xml --invoices inv.csv --vendors v.csv --answers a.csv"` |

## 🎯 Why it is different

- **One check across the vendor's email, the books and the bank.** Payment apps see only the payments made through them, and the ERP's AI sees only one company's books.
- **No made-up numbers.** Plain code computes every figure and verdict. An answer that states a figure no tool returned is sent back ([pattern 180](GRAPH_PATTERNS.md)). What the code cannot place goes to a person.
- **Nothing moves money on its own.** The agent's only writes are a hold, its release, a recorded callback and a payment run (a bank file in the outbox), each approved by a person and recorded exactly once. It never pays, posts to the ERP, changes where a vendor is paid or contacts a vendor.
- **It is not a better matcher.** QuickBooks and Xero match the easy lines and close the month. This agent matches bank lines only to find what a control needs after the money left: a payment no approved run asked for, or sent to another account than the run asked for, an invoice paid twice, and the lines no rule could place.

## 📋 Status

| | |
|---|---|
| **Built** | Bank-change email → hold → recorded callback → release, with an evidence page per hold · a phone changed before the bank details is a critical alert · invoice entered twice → hold · payment-batch screen (CSV, pain.001) · a payment run that writes the bank file (SEPA, or NACHA for US dollars) without held or unclean payments · every payment out traced to its run and account · statement files (MT940, camt.053, CSV) that must foot · the ERP's bill export, nothing guessed · a daily worklist, daily or on request · the finance jobs as one container: a file dropped in a folder, the mail watcher and the daily check start on their own
| **Next** | The approver's identity passed to the tools (so "a second person" means whoever approves) · reading vendor changes from QuickBooks, read-only, so a change made there starts the same hold |
| **Not claimed** | Accuracy on a customer's own data (none read yet) · a live bank or ERP connection (a person hands over files) · a bank accepting the bank file |

What is built and what is not: [docs/FINANCE_CONTROL.md](FINANCE_CONTROL.md). The data: [docs/FINANCE_DATA.md](FINANCE_DATA.md).

## 🔍 Where a number comes from, and when a hold may lift

The two things a reviewer asks first. **A figure is a tool's result, never the model's**, and **a hold is lifted by rule, not by someone saying so**.

<details>
<summary><b>Where a number comes from:</b> one turn, step by step</summary>

```mermaid
sequenceDiagram
  actor Person
  participant Model
  participant Gate as Approval gate
  participant Tool as Tool (plain code)
  participant Ledger as Ledger (Postgres)
  participant Check as Answer check
  Person->>Model: Prepare the payment run for everything due by 15 December
  Model->>Gate: prepare_payment_run (a date or invoice ids, never an amount)
  Gate->>Person: a card saying in words what it would do
  Person->>Gate: approves
  Gate->>Tool: run it, exactly once
  Tool->>Ledger: owed amounts, vendor accounts, open holds
  Ledger-->>Tool: rows
  Tool-->>Model: figures, verdicts, a Source line
  Model->>Check: the answer
  Check-->>Person: sent on, or sent back if it states a figure no tool returned
  Note over Model,Tool: A read-only question (trace_payments, list_exceptions) skips the gate
```

</details>

<details>
<summary><b>When a hold may lift:</b> the four checks a release must pass</summary>

```mermaid
flowchart TD
  A["Someone asks to lift a hold<br/>for changed bank details"] --> B{"A callback recorded<br/>for this email?"}
  B -- no --> N1["Refused: phone a number on file<br/>before the email, then record the call"]
  B -- yes --> C{"Did the vendor confirm<br/>the change?"}
  C -- no --> N2["Refused: the hold stays"]
  C -- yes --> D{"Number on file before the email,<br/>at least 7 days old unless it came with<br/>the first load, and not a swap made<br/>within 30 days before the email?"}
  D -- no --> N3["Refused: that call does not count"]
  D -- yes --> E{"Lifted by someone other than<br/>the person who recorded the call?"}
  E -- no --> N4["Refused: a second person lifts it"]
  E -- yes --> OK["An approver confirms and the release<br/>is recorded with who and why"]
```

</details>

## 📊 The data, its problems, and how they are handled

The agent reads files and emails that a bank, an ERP or a stranger wrote, so they arrive with the problems real files have. Code handles each the same way every time, and what no rule can settle is left for a person with the reason: nothing is repaired or guessed. The demo's data has these problems on purpose, in the layouts real exports use; the readers were also run on real files others published ([sources](BRIEF_SOURCES.md#the-data-behind-the-demo)). What is kept, and for how long: [docs/FINANCE_DATA.md](FINANCE_DATA.md).

| Data, and where from | The real problem | What happens |
|---|---|---|
| **Bills and credit notes** (the ERP's CSV export, dropped in a folder) | Not a clean list: a title above the header, `1.240,00` and `dd.mm.yyyy`, a voided bill, a payment and a total line among the bills | Columns found by name, in the format set once per client. What is not a bill is left out, and each row is said |
| Bills | **Missing value:** a bill with no number | Kept, not guessed, and counted in the team's notice: only its amount can place it |
| Bills | **Duplicate:** one bill entered twice, its number written two ways (`INV-5001`, `5001`) | Compared by their digits they are one bill: the agent names the pair and proposes holding the later copy. A file that spells one vendor two ways is refused, for a person to fix |
| **Bank statements** (MT940, camt.053, CSV) | A file that does not add up, a row that cannot be read, a CSV with one signed amount column | Must foot (opening + lines = closing, to the cent) or is refused whole, with how far off and which way. Unreadable rows are listed with the reason. The sign is never guessed |
| Bank lines against what was paid | **Duplicate:** an invoice paid twice. **Names differ:** the bank prints `PAYSTREAM`, the books say `PayStream` | Every payment out is traced to the run and the account that asked for it: outside every run, sent to another account, paid twice, or not yet seen. The payment nobody asked for is still found |
| **Vendor emails** (a shared mailbox, read-only) | A lookalike sender, failed authentication, a "new bank details" email that may be fake | Flagged by code before any model reads it. The text is data, never an instruction, and a hold must cite an email that exists |
| **Sources that disagree:** the email's new account and phone against the books' history | Which number is safe to call? | The one on file before the email. A number that replaced another within 30 days before it is never offered, and one added after the first load waits 7 days. A phone changed just before the bank details is a critical alert |
| **Payment batches** (from another system) | A held or already-paid invoice, an unknown payee, a bad IBAN, a changed account | Screened line by line. A batch that is not safe starts a screening run that says why, per line |

**Placing a bank line on a bill**, for the daily check, is plain code as well: an invoice number in the memo (`INV-0042`, `0042`, `42` and `PMT ACME INV 42` are one invoice), a vendor name from a table a person can read and correct, and an exact amount. Every decision carries the sentence that justifies it: `matched`, `partial` (the rest is still owed), `duplicate` (a second payment of an invoice already settled), or `unmatched`, which is left for a person. The rules and their reasons are in [reconciliation.py](../app/domains/finance/rules/reconciliation.py).

The seeded month (`python -m scripts.tools.finance_sample`) plants the problems real statements have (two date and number formats, a vendor spelled several ways, a memo the bank cut short, a bill entered twice, one paid twice, a payment 2% short) and scores 1.00 on every outcome. **That is a regression guard, not an accuracy claim:** the same person wrote the data and the rules. A pilot measures accuracy with `make finance-year` on a client's own year, scored against the bookkeeper's answers.

## 🛠️ The tools, playbooks and investigators

The agent has three kinds of parts. **Tools** are plain code that reads the ledger, or writes it after a person approves. **Playbooks** (skills, loaded with `skill_search` and `use_skill`) are instructions it follows when an event or a question matches. **Investigators** (subagents, started with `run_subagent`) look into one thing in their own context with read-only tools and report what those tools returned; their figures pass the same number check as the agent's own.

**Tools.** The reads below are `read_only`, tenant-scoped, take a period, a vendor, an invoice or a batch id (never a query), and end with a `Source:` line naming the tables, the period and the row counts. Text a payer or a bank wrote (a name, a memo, the reason a row was refused) is returned inside the untrusted frame.

| Tool | Answers |
|---|---|
| `reconciliation_summary(start, end)` | How the period stands: lines per outcome, the amount in unmatched and duplicate lines per currency, rows excluded, invoices entered twice |
| `list_exceptions(start, end, kind)` | The lines a person should look at, each with the sentence that says why (at most 25; the count says how many) |
| `find_duplicate_payments(start, end)` | Payments made a second time, the first payment, the amount that may be recoverable, and the ERP double entries |
| `vendor_position(vendor)` | One vendor's invoices (settled, part-paid, open) and what is still owed per currency |
| `screen_payment_batch(batch_id)` | A payment batch a person submitted, checked line by line against the books: a held or already-paid invoice, an unknown payee, an account that is not the one last paid; says whether the batch is safe to send |
| `trace_payments(start, end)` | Each payment out of the bank against the approved payment runs: traced, outside every run, sent to another account than the run asked for, paid twice, or not yet seen |
| `get_hold_evidence(invoice_id)` | One invoice's holds as an evidence record: the email and when it arrived, the number called, who called and what the vendor said, who released the hold and why |
| `list_pending_actions()` | The holds already recorded and still waiting for the payment run |

The writes are `hold_payment`, `release_hold`, `record_callback` and `prepare_payment_run`; each waits for a person's approval. Around them: `read_mail` and `count_similar_mail` (a vendor's email and the checks recorded on it), `search_docs` (the firm's own documents), `web_search` and `read_vendor_page` (outward, each waits for a person) and `ask_clarification`.

**Playbooks** (`app/domains/finance/skills/`):

| Playbook | Starts when | What it does |
|---|---|---|
| [mail-vendor-bank-change](../app/domains/finance/skills/mail-vendor-bank-change/SKILL.md) | A vendor's email asks to be paid somewhere else | Proposes holding the vendor's unsettled invoices and names the email and the numbers on file before it. It never changes where a vendor is paid |
| [mail-vendor-question](../app/domains/finance/skills/mail-vendor-question/SKILL.md) | A vendor's email asks about a statement or an invoice | Looks up the vendor's position and tells a person what it asks. It holds nothing, and a message that names a new account is handed to the bank-change playbook |
| [payment-batch-screen](../app/domains/finance/skills/payment-batch-screen/SKILL.md) | A payment batch has been screened | Explains each line that is not clean and what it needs. It never changes a verdict |
| [daily-bank-check](../app/domains/finance/skills/daily-bank-check/SKILL.md) | A statement lands, every night, or "give me the worklist" | Traces payments to runs, places bank lines on bills, finds payments made twice and bills entered twice, proposes holds, and ends with what needs a person |

**Investigators** (`app/domains/finance/subagents/`):

| Investigator | Looks into | Reports |
|---|---|---|
| [vendor-change-investigator](../app/domains/finance/subagents/vendor-change-investigator/AGENT.md) | One bank-change email | How its checks and sender compare with the vendor's other mail, and what the firm's documents require before a change is accepted |
| [exception-investigator](../app/domains/finance/subagents/exception-investigator/AGENT.md) | One bank line no rule could place | The line, the vendor's open invoices, and anything in the firm's documents that might explain it: a hint for a person, never a settlement |

## 🔒 Safety model

From the [constitution](../.specify/memory/constitution.md), whose non-negotiable principles are tenant isolation, mandatory approval and exactly-once side effects. They matter more here than in a chatbot,
because the data is a company's bank lines.

- 🏢 **Tenant isolation fails closed.** The tenant comes from the verified request, never from message text or a tool argument; every `fin_*` statement names it, and a test proves another tenant's agent reads nothing.
- ✋ **Approval is mandatory.** Every tool declares `read_only`, `mutating` or `outward`; a write or an outward call pauses for a person. The finance reads are `read_only`; `hold_payment`, `release_hold`, `record_callback` and `prepare_payment_run` are `mutating`, wait for an approver, and are never auto-approvable; `web_search` and `read_vendor_page` are `outward` and wait for a person too.
- 1️⃣ **A write happens once.** Mutating tools run through `app/core/tool_idempotency.py::idempotent` and a row-level unique key, so a retried or replayed call posts nothing twice. A match or a hold is also keyed by the decision itself (kind, invoice, line), so a replayed turn under a new call id records nothing new, and a payment run is named by a digest of its payments, so preparing the same set twice is one run.
- 🪪 **A bank-detail email never changes where a vendor is paid, and never lifts its own hold.** The watcher's fraud checks run first; the playbook only holds the vendor's unsettled invoices. A hold is released only after a recorded callback to a number the firm had before the email, by a person other than the one who recorded the call; a number that replaced another around the email is never offered as the one to call. No tool edits a vendor or its account.
- 📤 **A file, not a payment.** A payment run writes a bank file with only the payments that passed the screen (held invoices are never in it). A person uploads it and the client's signatory approves it in the bank; nothing here sends it, and the next statement is traced back to the run and the account it asked for.
- 🔢 **Figures come from tools.** An answer that states a number no tool returned this turn is sent back, and replaced if it repeats; the tools add up amounts per currency, so a total is a result and not a guess.
- 🧾 **Text from outside is data.** A bank memo or a payer's name is framed as untrusted before the model sees it, and a test plants a closing tag in a memo to prove it cannot end the frame.

## 🧱 The runtime underneath

The finance domain is a plug-in to the runtime every domain here shares: one LangGraph graph (`app/agent/graph/`), a domain's tools and prompt supplied as a manifest and a plugin
(`app/ports/outbound/domains.py`), ports and adapters for every external system (`app/ports/`, `app/adapters/`, wired in `app/bootstrap.py`), a Redis Streams queue with stateless workers, LiteLLM as the
only model gateway, Postgres for the app's data, an S3-compatible object store (RustFS in dev) for the finance drop folder and the bank file, Langfuse and OpenTelemetry for traces, FastAPI plus a React web client, and a Go edge-auth front door (`services/authlimit/`). The rings, the ports and the tests that
enforce the dependency rule are in [docs/ARCHITECTURE.md](ARCHITECTURE.md); the whole system as diagrams is [docs/ARCHITECTURE_DIAGRAMS.md](ARCHITECTURE_DIAGRAMS.md).

The four example domains it shipped with (`ecorp`, `support`, `ops`, `sales`) are still in `app/domains/` and run on the same graph; they are not part of this project's scope, and this README does not document them.
Their features (retrieval, Telegram and Slack approvals, the MCP gateway, the team mailbox, billing) are in the files [docs/README.md](README.md) maps.

## ✅ Testing

| Tier | Command | Needs |
|---|---|---|
| Hermetic (the CI gate) | `make test` | nothing |
| Lint, types | `make lint` · `make typecheck` (`mypy --strict`) | nothing |
| Integration | `make test-integration` | Docker (testcontainers) |
| Live | `make test-live` | Docker, a model, the full stack |

A bug fix lands with a regression test that fails without it. The seeded month is the finance tests' one source of truth: change a rule and `tests/scripts/tools/test_finance_sample.py` says which line's answer moved.

## 📁 Where things are

| Path | What |
|---|---|
| `app/domains/finance/rules/` | The pure rules, standard library only: `reconciliation.py` (matching), `callback.py` (whom to call, who may release), `payment_screen.py`, `payment_run.py` and `nacha.py` (the bank file), `run_trace.py` (payments out traced to a run and an account), `hold_evidence.py` (the evidence record), and the statement and ledger readers |
| `app/domains/finance/` | The module: `ports.py` (the ledger port), `store.py` (Postgres), `usecases.py`, `tools.py` and `action_tools.py` (reads and approved writes), `callbacks.py`, `payment_run.py`, `hold_evidence.py`, `display.py`, `prompt.md`, `domain.py`, `skills/` |
| `postgres-init/39-finance-ledger.sql` · `40-finance-actions.sql` · `43-finance-statements.sql` · `45-finance-payment-screen.sql` · `46-finance-tidy.sql` · `47-finance-callbacks.sql` · `48-finance-payment-runs.sql` · `49-finance-counterparty-account.sql` | The ledger, the holds, the bank statements, the vendor accounts and batches, the vendors' phones and the callbacks, the payment runs; 46 brings an older database to the same shape, 49 adds the account a bank line's money went to (`make appdata-migrate` applies them all) |
| `scripts/jobs/finance_jobs.py` · `finance_drop.py` · `finance_daily_check.py` · `app/adapters/inbound/api/routers/finance.py` | The container that starts the work on its own (`make finance-jobs-up`): the drop folder, the mail watcher, the daily check · the evidence page and CSV of a hold (`GET /v1/finance/holds/{invoice_id}/evidence`) and the overview behind the web client's Controls page (`GET /v1/finance/overview`) |
| `scripts/tools/finance_sample.py` · `finance_load.py` · `finance_export.py` · `finance_screen.py` | The seeded month and its score · the loader (`make finance-load`) · the open holds for the payment run (`make finance-export`) · the payment-batch screen and the vendor accounts it compares with (`make finance-screen`) |
| `app/domains/finance/rules/statement_files.py` · `app/domains/finance/statement_import.py` · `scripts/tools/finance_statement.py` · `finance_year.py` · `scenarios/statements/` | The MT940, camt.053 and CSV readers · the check that a file foots before it is stored · `make finance-statement` and `make finance-year` · bank files in real layouts (invented content) |
| `app/domains/finance/rules/ledger_files.py` · `app/domains/finance/ledger_import.py` · `scripts/tools/finance_invoices.py` · `scenarios/ledger/` | The ERP's invoice and vendor files read one row per bill, nothing guessed · `make finance-invoices` · files in the shapes real exports take (invented content) |
| `tests/domains/finance/rules/test_reconciliation.py` · `tests/domains/finance/` | The rules, one trap each · the store, use cases and tools |
| `docs/BRIEF.md` · `docs/DEMO.md` · `docs/FINANCE_CONTROL.md` · `docs/FINANCE_DATA.md` · `docs/ORIGIN.md` | The one-page brief · what runs, in what order · what is built and what is not · the data: what comes in, what is kept, what goes out · where this repository comes from |

## 🚧 Known gaps

- **Real layouts, limited data.** The readers were checked on real files others published and follow the layouts the banks and ERPs document, and the demo's data adds problems on purpose. No customer's own bank or ERP file has been read yet: a pilot's first week is `--check` on the client's own files.
- **No live connections.** A person exports the bank statement and the ERP's bills as files, or drops them in a folder; there is no bank API and no QuickBooks connection.
- **The hold stops what the firm prepares.** A client who pays straight from BILL, QuickBooks Bill Pay or a bank portal is not stopped, and a bank change made there is not seen yet.
- **The bank file has not been uploaded to a bank's portal or checked by a bank.** It is SEPA `pain.001`, or NACHA for US dollars, checked against the format's own arithmetic.
- **"A second person" is the signed-in person of the conversation,** not whoever clicks approve, and the evidence record is assembled from the rows: it is not tamper-evident.

## 📚 Further reading

[docs/BRIEF.md](BRIEF.md) · [docs/DEMO.md](DEMO.md) · [docs/DEMO_REFERENCE.md](DEMO_REFERENCE.md) · [docs/FINANCE_CONTROL.md](FINANCE_CONTROL.md) · [docs/FINANCE_DATA.md](FINANCE_DATA.md) (this project) · [docs/ORIGIN.md](ORIGIN.md) · [docs/ARCHITECTURE.md](ARCHITECTURE.md) · [docs/GRAPH_PATTERNS.md](GRAPH_PATTERNS.md) (the graph, each pattern with the bug that motivated it) ·
[docs/TOOL_PATTERNS.md](TOOL_PATTERNS.md) · [docs/ACCESS_PATTERNS.md](ACCESS_PATTERNS.md) · [docs/README.md](README.md) (the map of every pattern) · [.specify/memory/constitution.md](../.specify/memory/constitution.md) · [deploy/README.md](../deploy/README.md) (the runbook)
