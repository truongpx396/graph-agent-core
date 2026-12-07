# Tool patterns: data access, MCP, the sandbox and web search

How tools reach data and the outside world without becoming a way around the approval gate or tenant isolation. The gate itself (every non-`read_only` call is approved) is GRAPH_PATTERNS.md 15. Numbers are shared with the other pattern documents ([index](README.md#pattern-numbers)).

| # | Lesson |
|---|---|
| 21 | Fixed-tool structured data access, plus MCP exposure |
| 28 | Consuming a remote MCP tool catalog |
| 32 | Credential scrubbing on tool output |
| 50 | Web crawling (crawl4ai) and a sandbox (OpenSandbox over MCP) |
| 78 | A published MCP server acts for whoever launched it, and a remote server is untrusted input |
| 87 | A web search is a read that sends text out and spends money, so it waits for a human |
| 108 | A metric that could not be read is not a normal one |
| 110 | Opening a ticket and handing it to a person is one call |

### 21. Fixed-tool structured data access, plus MCP exposure
`query_employees` is a closed, typed Postgres query: `tenant` (from `SecurityCtx`), a `department` enum and `name_contains` are the only variables, every query is parameterized and ANDs `WHERE tenant = %s`. There is no `execute(sql)`: the access boundary lives in reviewable code, not in a string the model writes. The MCP server wraps the same query under a separate trust boundary (78).
- **Use when:** HR lookups, order status, inventory counts, wherever text-to-SQL is tempting and exactly wrong.

### 28. Consuming a remote MCP tool catalog
`load_remote_tools(...)` (`app/adapters/outbound/mcp/client.py`) connects to an MCP server and wraps each tool as a `StructuredTool`.
- **`capability_overrides` is the only source of truth.** MCP annotations are self-reported hints; an unnamed tool defaults to `outward`, so the approval gate applies with no special case.
- **Async only, one shared connection per server and loop** (`connection.py`). What the remote says is input, not fact (78).

### 32. Credential scrubbing on tool output
`app/core/scrubbing.py`, at the one chokepoint every tool result passes: static patterns for credential shapes (API keys, AWS ids, `password=`, `user:password@`, JWTs) plus this deployment's own configured secrets. Tool output specifically, because a raw DB row can carry a credential into `ToolMessage.content` without passing through the model's input. Fails open (logged).

### 50. Web crawling (crawl4ai) and a sandbox (OpenSandbox over MCP)
crawl4ai (`app/adapters/outbound/crawl4ai/web_crawler.py`) renders JS-heavy pages; OpenSandbox, consumed over MCP through 28, runs code in isolation. Both go through the SSRF guard (`app/core/url_safety.py`) and every tool is `outward`.
- **Wrap narrow:** a 3B model given OpenSandbox's ~19 tools hallucinated a `sandbox_id`. `app/domains/shared/sandbox_session.py` does lookup and creation in code and exposes four flat tools; `run_python_in_sandbox` takes the script as a plain argument because the model broke shell quoting.
- **Bug:** two simultaneous tool calls arrived glued into one entry. `parallel_tool_calls=False` was a no-op; the fix is the LiteLLM chunk-index patch (`deploy/dev/litellm-patches/sitecustomize.py`), which is load-bearing.
- **Bug:** a many-to-one rewrite of a Telegram id let two tenants share a sandbox (Principle I). Tenant and conversation id are now separate SHA-256 tags, filtered on both, and `tenant` is a required keyword on every sandbox helper.
- **Not verified against a real service:** that the sandbox honours the metadata filter and its "no network egress" claim (spec 009, A2).

### 78. A published MCP server acts for whoever launched it, and a remote server is untrusted input
One rule runs through both directions (`app/adapters/inbound/mcp/` publishes, `app/adapters/outbound/mcp/` consumes): the other side of the pipe is not where a trust decision gets made.
- **Bug:** the model chose the tenant. `query_employees` took `tenant` and `principal` as arguments, so a page a connected assistant had read could name another tenant. Identity is now bound at process start (`MCP_TENANT`, `MCP_PRINCIPAL`); no tool exposes either; a server started without one exits before serving.
- **A remote catalog is pinned.** A tool description is text the model obeys, which is where tool-poisoning lives. `pinned` maps each expected tool to a hash of its name, description and schema (`tool_fingerprint`): an unlisted tool is dropped, a changed one is dropped and counted (`McpToolCatalogChanged`).
- **What comes back is rendered, scrubbed, then bounded** (`app/core/output_limits.py`). Scrub before cutting, or a key straddling the cut splits into halves no pattern recognises.
- **Never a second send of a call that may have run** (`connection.py`). mcp 2.x cannot tell a call that never left from one the server ran and died on, so the connection pings first; a call in flight is NOT replayed (Principle IV).
- **mcp 2.x because `opensandbox-mcp` 1.1 is.** The SDK's `Client` class is not used: its protocol revision removes `ping`, which the no-replay guard rests on. SDK, bridge, server and sidecar images move together, with digests.
- **Gap:** nothing authenticates whoever starts a published server over stdio; the networked case is ACCESS_PATTERNS.md 82.

### 87. A web search is a read that sends text out and spends money, so it waits for a human; what comes back is data and must not look like a citation
`web_search` (serper.dev: `app/adapters/outbound/web/serper.py`, tool in `app/domains/shared/web_search.py`) is the missing first half of the page-reading tools in support, ops and sales.
- **`outward`, though it changes nothing:** the query is model-written text sent to a third party and every call spends a credit. It is wrapped in `idempotent()`, so a replay returns the stored result.
- **Never numbered `[1] [2]`:** those are the knowledge base's (`graph/citations.py`). A result is a title, an address and a snippet, framed with `frame_untrusted`; a bracketed number in a snippet becomes `(n)`.
- **Only a connection that never opened is retried** (a read timeout may have been billed). A blank query is refused (it was billed). Provider error text never reaches the model.
- **Always declared, even with no key:** the tool list must not change between deploys, or a thread paused on it could not resume. With no key it answers "web search is not set up".
- `agent_web_search_total{outcome}` and `WebSearchProviderRefusing`; `make web-search-check` makes the one real call (one credit).
- **Gaps:** an out-of-credits account and a 429 were never observed; only `organic` results are read; the spend is not metered (no per-tenant quota or result cache); nothing scans the query for customer data beyond the prompt and the human at approval.

### 108. A metric that could not be read is not a normal one
`fetch_metrics_summary` (and the cron digest) reads each alert expression from Prometheus. A query that fails, answers nothing or answers NaN is `None`, and a `None` is never an anomaly. What it says when nothing is past a threshold is therefore its own function (`metric_checks.py::no_anomaly_line`): all unread says this is not an all-clear, some unread names them, and only a full set of readings says every metric is normal.
- **Bug:** the app containers had no `PROMETHEUS_URL`, so every query dialled the container itself and the ops agent answered "every metric is within its normal range".
- **Gaps:** a ratio whose numerator has never had a sample (no failed turn yet) is unread, not 0, so a quiet system reports "no data" for it. In production the app droplet cannot reach the observability droplet's Prometheus by default.

### 110. Opening a ticket and handing it to a person is one call
`create_ticket` takes an `escalation_reason`: with one, the ticket is inserted already `escalated` (one statement) and the team channel is told. It is still one `mutating` call behind one approval, whose card shows the reason, with the same `tool_call_id UNIQUE`; `escalate_to_human` stays for a ticket that already exists.
- **Bug:** as two calls, `qwen2.5:7b` sent create and escalate together with a guessed ticket number, or never made the second, and then told the customer a person would review it.
- **Gaps:** the model decides whether to give a reason: `gemini-3.5-flash-lite` also escalates an ordinary "dashboard won't load" (`qwen2.5:7b`, which serves that question, does not). Every longer description that stopped it made qwen print the call as text instead of making it, so the short one stayed. The team-channel post can repeat on a replay, as `escalate_to_human`'s can.

### 148. A run reads a stored message through one read-only tool: the system's facts outside the frame, the sender's words inside it
`read_mail(ref)` and `count_similar_mail(ref)` (`app/domains/shared/mail_tools.py`, `read_only`, in support, ops and sales) are the only way an agent sees what a message says. The run's first message is built by the server from a closed form (a playbook, a reference, labels; pattern 143 in ACCESS_PATTERNS.md) and holds nothing the sender wrote.
- **Two parts, kept apart on purpose.** What the code found (the risk, the named flags, the category, the labels, and a plain warning when the risk is `suspicious` or `hostile`) is written outside any frame, in words the sender cannot choose. What the sender wrote (address, `Reply-To`, subject, attachment names, text) is inside `frame_untrusted`, whose closing tag the text cannot forge (`tests/domains/shared/test_mail_tools.py` holds that an attack ending the frame leaves exactly one real closing tag).
- **Who may call them is pattern 150 (ACCESS_PATTERNS.md):** the runner or an approver of the domain, judged on the verified roles. Before it, the tenant was the only check and any person who chatted with the agent and knew an id could read the inbox.
- **The tenant is the ctx's.** The argument is one reference, validated against the system-run pattern before it reaches SQL; `MailStore.item` and `count_similar` filter on the tenant inside the statement, so another tenant's reference reads as absent with the words of one that never existed.
- **`count_similar_mail` returns a number**, never another message's text: how many other items of the same category this tenant received in the last 24 hours.
- **Why `read_only`, and no `idempotent()`:** nothing is written, sent or fetched from outside, so there is no effect to deduplicate and no approval to wait for. What a run DOES with a message (a ticket, a comment, a follow-up) is a tool of the domain with its own tier, and it waits for an approver of that domain as always (constitution Principle II). The playbooks (`mail-customer-complaint`, `mail-incident-report`, `mail-inbound-lead`) are skills of the three domains and add no tool.
- **Why the body is stored and the tool reads Postgres, not Gmail:** a tool that asked Gmail would put a mailbox credential in every worker and the API, one tool bug from the whole mailbox. The credential lives in the job's environment only (`specs/033-team-mailbox/research.md` section 2).
- **Gaps:** `make prompt-check` was not run on the two tool descriptions or the three playbooks, and no real model was seen choosing a write from a playbook (the end-to-end run of specs/032 uses a scripted model); the frame is a request to the model, not a guarantee, and the approval gate is what holds when it is ignored.

### 151. A run reads as the runner and writes as the approver: look a problem up through the team's view, never the caller's
The `mail-customer-complaint` playbook told the agent to check whether the same problem was already tracked with `list_my_tickets`. That tool lists tickets by the CALLER's identity (`support_tickets.requester`), and in a system run the caller changes: the reads happen as the service account that started the run, and a write that waited for an approver runs as whoever answered it (pattern 144, ACCESS_PATTERNS.md). A ticket an earlier mail run opened was therefore the approver's, never the service account's, so the lookup found nothing and every report of one problem became a new ticket. Found on 2026-12-07 by reading the code for what the playbook claimed (`tests/integration/test_system_run_real_stack.py` already said the requester is the approver).
- **`list_team_tickets` (`read_only`, support):** the tenant's newest tickets of every requester (`TicketStore.list_team_tickets`, tenant in the statement, bounded to 25), framed as untrusted because a subject is text a model wrote from a customer's mail. It is checked like the mail tools (pattern 150, ACCESS_PATTERNS.md): the runner or an approver of the domain, nobody else, because it crosses the requester scoping that `list_my_tickets` exists to keep. `ticket-researcher` has it, and the playbook sends the specialist there.
- **The rule for the next tool:** a lookup that a run's read makes about work its writes produce must not be keyed by the identity that made the write. Name the key (a reference in the text, the team) and test it as the runner.
- **Held by:** `tests/domains/support/test_team_tickets.py`, `tests/domains/support/test_mail_complaint_scenario.py` (a second complaint about a tracked problem is a comment on its ticket, not a second ticket) and, against a real Postgres, `tests/integration/test_support_team_tickets_real_postgres.py` (a lookup by requester sees none of what an approver's answer wrote).
- **Gaps:** the playbook asks a specialist to judge "the same problem" from subjects alone; a wrong match comments on the wrong ticket, and an approver sees the comment before it is written. Tickets have no closed state in this app (only `open` and `escalated`), so a long-resolved ticket still appears until it ages out of the newest 25.

### 152. A review reads the week as numbers it can trust and a few messages it must not: counts are closed words, an address is data
The weekly mailbox review (specs/033 "Scenario B", playbook `mail-weekly-review`, ops) has to talk about many messages without being handed many messages' text. Three read-only tools (`app/domains/ops/mail_review.py`) split what it may know by who could have written it.
- **`mail_week_overview` is not framed, on purpose, because nothing a sender wrote is in it:** counts by kind, by what the pipeline did and by what the checks found; arrivals per day; the references of messages that fell through with the closed reason the code wrote (a value that is not a plain code word is not printed); and the team's open runs, listed by the title the server built from two checked tokens and how long each has been quiet. A test plants a subject and a body in every row and asserts none reaches the text.
- **`list_repeat_senders` and `mail_sender_history` ARE framed:** an address is text the sender controls. A planted closing tag leaves exactly one real one (`tests/domains/ops/test_mail_review_tools.py`).
- **"Unanswered" is what the store can know, and the playbook says so.** A run was started for the message and, 48 hours after it arrived, no message from the mailbox was seen in its thread: the watcher reads the mailbox's own Sent folder, still read-only (RUNTIME_PATTERNS.md 154). The overview lists those references oldest first with the full count; a row stored before threads were kept is never claimed unanswered, and the review must say that a reply sent from a person's own address is not seen. An earlier draft of this pattern said it could not be built on a read-only mailbox: the Sent folder is readable under the same scope.
- **Same guard as the per-message tools** (pattern 150, ACCESS_PATTERNS.md): the runner and the domain's approvers, judged on the verified roles, with the tenant in every statement. Window 7 days, a sender is "repeated" from 3 messages, lists are bounded (8 senders, 10 unplaced, 10 open runs).
- **The review's writes stay the domain's:** one `post_to_team_channel` and at most two `log_incident` as ONE batch an approver answers once (patterns 119 and 134 of GRAPH_PATTERNS.md say how a batch pauses). The playbook tells the post to carry counts, references, incident numbers and sender DOMAINS, never an address, a subject or a message's words; that is a request to the model, and the approver reads the exact text on the card before it is posted.
- **Gaps:** the SQL ran against a real Postgres (`tests/integration/test_mailbox_real_postgres.py`) but no `EXPLAIN` was run, so a very large mailbox's grouping is unmeasured (the table is bounded by `MAIL_RETENTION_DAYS`); a free-mail address is reported like any other; no real model has run the twelve steps (the scripted whole-graph test shows the machinery only); the review is started by an approver asking for it, and a Monday cron that starts it as a system run is not built.

