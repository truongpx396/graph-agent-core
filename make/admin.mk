# Back-office operator commands: run once and exit (the long-running loops are in host.mk). Included by the Makefile.

##@ Sweeps and digests

ops-digest:  ## One-shot metrics digest from the ops bot to the team channel (cron it)
	python -m scripts.jobs.ops_digest

followup-sweep:  ## One-shot sweep of due sales follow-ups, drafting nudges for a human to review (cron it)
	python -m scripts.jobs.followup_sweep

finance-load:  ## Load the seeded sample month into a tenant's finance ledger (TENANT=ecorp): adds, deletes nothing; ARGS=--replace swaps the whole ledger; needs `make up`
	python -m scripts.tools.finance_load --tenant $(or $(TENANT),ecorp) $(ARGS)
finance-export:  ## The open holds as CSV for the payment run: ARGS="holds --tenant ecorp"; needs `make up`
	python -m scripts.tools.finance_export $(ARGS)
finance-statement:  ## Read bank statement files (MT940, camt.053, CSV) into a tenant's ledger; each must foot: ARGS="--tenant ecorp nov.sta" (`--check` reads and foots only, no database, nothing stored)
	python -m scripts.tools.finance_statement $(ARGS)
finance-invoices:  ## Read the ERP's invoices and vendor list (CSV) into a tenant's ledger: ARGS="--tenant ecorp --invoices bills.csv --currency USD --format us" (`--check` reads and describes only, no database); needs `make up`
	python -m scripts.tools.finance_invoices $(ARGS)
finance-year:  ## The one-year test: a year of statement files scored against the team's own answers, no database: ARGS="--statements *.sta --invoices inv.csv --vendors v.csv --answers a.csv" (`--synthetic` is a made-up year)
	python -m scripts.tools.finance_year $(ARGS)
finance-screen:  ## Screen a payment batch before it goes to the bank; writes nothing, exit 1 when it is not safe: ARGS="--tenant ecorp check batch.csv" (also `accounts import|verify|paid|list`); needs `make up`
	python -m scripts.tools.finance_screen $(ARGS)
finance-demo-files:  ## Write the demo client's vendors.csv and bills.csv (docs/DEMO.md): OUT=dir, default var/finance-demo
	python -m scripts.tools.finance_demo files $(or $(OUT),var/finance-demo)
finance-demo-accounts:  ## Record the accounts the demo vendors were last paid on, as a firm's payment history does (TENANT=ecorp, the demo's tenant); needs `make up`
	python -m scripts.tools.finance_demo accounts --tenant $(or $(TENANT),ecorp)
finance-demo-bank:  ## The made-up bank: the statement for a payment run's file, plus any payment nobody asked for: ARGS='--out var/finance-demo/dec15.sta --outside "PayStream=1240.00=URGENT"' (reads the run's file from the drop folder's outbox, or name one first; booked on the day the run's file asked for; --day overrides)
	python -m scripts.tools.finance_demo bank $(ARGS)
finance-demo-statement:  ## Demo steps 5 and 5b: the bank's statement for the payment run, with a payment nobody asked for and one sent to another account on it, written and dropped into the inbox; needs `make up`, after the run (step 3)
	python -m scripts.tools.finance_demo statement
finance-demo-drop:  ## Put the files in DIR (default var/finance-demo), or the one FILE, into the drop folder's inbox, as the MinIO console would; after the phone swap name the statement (FILE=var/finance-demo/dec15.sta), a whole folder sends the old vendors.csv again; needs `make up`
	python -m scripts.tools.finance_demo drop $(or $(FILE),$(DIR),var/finance-demo)
finance-demo-swap:  ## Demo step 1b, the fraud's first move: drop vendors-moved.csv (PayStream's phone replaced) into the inbox; after finance-demo-drop, before the email; needs `make up`
	python -m scripts.tools.finance_demo drop $(or $(FILE),var/finance-demo/vendors-moved.csv)
finance-reset:  ## Put the finance demo back to its start from any step: clears the tenant's ledger, finance conversations, cached answers, notices, demo mail and drop folder, then loads the books again (TENANT=ecorp; ARGS=--dry-run counts only, ARGS=--empty skips the reload); dev only; needs `make up-all`
	python -m scripts.tools.finance_reset $(if $(TENANT),--tenant $(TENANT)) $(ARGS)

tool-call-dedup-sweep:  ## Delete stale tool_call_dedup rows past their retention window (cron it)
	python -m scripts.jobs.tool_call_dedup_sweep

# Cron it once the retention policy is decided.
checkpoint-sweep:  ## Delete conversations older than CHECKPOINT_RETENTION_DAYS (0 = off): ARGS=--dry-run first
	python -m scripts.jobs.checkpoint_sweep $(ARGS)

# Counts only; ARGS="--date YYYY-MM-DD". PRODUCTION_REVIEW.md R28.
answer-sample:  ## Count answers with an invented source or a missing or wrong attribution in yesterday's conversations (advisory)
	python -m scripts.jobs.answer_sample $(ARGS)

# Sizes: ARGS="--points 50000". PRODUCTION_REVIEW.md R26.
restore-drill:  ## Restore backups of seeded Postgres, Casdoor DB, Qdrant and Redis into fresh containers and time it (needs Docker)
	python -m scripts.checks.restore_drill $(ARGS)

usage-events-sweep:  ## Delete usage events older than USAGE_EVENT_RETENTION_DAYS (min 35); cron it once retention is decided
	python -m scripts.jobs.usage_events_sweep

# Run before deploying that change and once after, so the caps keep the month so far.
usage-events-carry-over:  ## One-time, idempotent: copy older usage_ledger history into usage_events (ARGS=--dry-run, --tenant acme)
	python -m scripts.tools.usage_events_carry_over $(ARGS)

billing-usage-sweep:  ## Delete billing usage events older than BILLING_USAGE_EVENT_RETENTION_DAYS, never an unfinished export
	python -m credit_billing.cli.usage_sweep

billing-inbox-sweep:  ## Delete applied/ignored webhook inbox rows older than BILLING_INBOX_RETENTION_DAYS, never open or quarantined ones
	python -m credit_billing.cli.inbox_sweep

##@ Spend, keys, credit wallet, billing schema

budget-policy:  ## Per-tenant and per-person spend-limit overrides: ARGS="show --tenant acme --principal alice"
	python -m scripts.tools.budget_policy $(ARGS)

# `export LITELLM_MASTER_KEY=sk-anything` first (the dev master key). The first command mints the app's key (LITELLM_APP_KEY, and OPENAI_API_KEY for host processes): a budget above the
# sum of every tenant's monthly cap. The second is the default per-person cap at the gateway.
#   make litellm-key ARGS="create --max-budget 60000 --budget-duration 30d"
#   make litellm-key ARGS="person-budget set --max-budget 1000 --budget-duration 1d"
#   make litellm-key ARGS="person-budget info"
litellm-key:  ## Mint or inspect the app's budget-capped LiteLLM key: LITELLM_MASTER_KEY=... ARGS="create --max-budget 8000"
	python -m scripts.tools.litellm_key $(ARGS)

credits:  ## Credit wallet CLI: ARGS="grant --tenant acme --amount 500 --by alice --reason '...'" (also adjust, show)
	python -m credit_billing.cli.credits $(ARGS)

# `make up` runs it too; this is for a database whose stack is already up (a pull that added a script).
appdata-migrate:  ## Bring an existing database up to the schema the app reads (the scripts that are safe to re-run)
	$(COMPOSE) run --rm -T appdata-migrate

billing-migrate:  ## Apply the billing schema scripts in order; safe to re-run
	python -m credit_billing.cli.migrate $(ARGS)

# This stack does not need it (`appdata-migrate` applies postgres-init/50-connected-apps.sql); it is the package's own way in, for another host.
connections-migrate:  ## Apply the connected apps schema to CONNECTED_APPS_DATABASE_URL; safe to re-run
	python -m connected_apps.migrate

billing-migrate-status:  ## Show which billing schema scripts are applied, pending or changed (ARGS=--check exits 1 if any is not current)
	python -m credit_billing.cli.migrate --status $(ARGS)

##@ Reconcile checks

credit-reconcile:  ## Wallet check: was every usage in the lookback window charged? Exit 0 ok, 1 drift, 2 unfinished, 3 database down
	python -m credit_billing.cli.reconcile $(ARGS)

usage-reconcile:  ## Meter check against the LLM gateway's spend log. Exit 0 agree, 1 drift, 2 unfinished; needs LITELLM_MASTER_KEY
	python -m scripts.jobs.usage_reconcile $(ARGS)

##@ People and tokens

# Needs TELEGRAM_PERSON_SECRET and the gateway stack's Casdoor.
telegram-person: front-door-secrets  ## Add, disable or enable a Telegram person at the authorization server: ACTION=add|disable|enable TELEGRAM_ID=<id>
	@test -n "$(TELEGRAM_ID)" || { echo "usage: make telegram-person ACTION=add|disable|enable TELEGRAM_ID=<telegram user id>"; exit 2; }
	@. $(FRONT_DOOR_SECRETS) && export CASDOOR_ADMIN_PASSWORD && python -m scripts.tools.telegram_person $(or $(ACTION),add) --telegram-id "$(TELEGRAM_ID)"

authlimit-revoke:  ## Void a person's tokens on every authlimit replica within seconds: TENANT=ecorp SUB=<person id>
	@test -n "$(TENANT)" -a -n "$(SUB)" || { echo "usage: make authlimit-revoke TENANT=<tenant> SUB=<subject>"; exit 2; }
	$(GATEWAY_COMPOSE) exec -T --index 1 authlimit /authlimit revoke --tenant "$(TENANT)" --sub "$(SUB)"

authlimit-block:  ## Refuse a person until unblocked (a platform's user: TENANT=acme~north SUB=acme~alice)
	@test -n "$(TENANT)" -a -n "$(SUB)" || { echo "usage: make authlimit-block TENANT=<tenant> SUB=<subject>"; exit 2; }
	$(GATEWAY_COMPOSE) exec -T --index 1 authlimit /authlimit block --tenant "$(TENANT)" --sub "$(SUB)"

authlimit-unblock:  ## Lift authlimit-block: TENANT=<tenant> SUB=<subject>
	@test -n "$(TENANT)" -a -n "$(SUB)" || { echo "usage: make authlimit-unblock TENANT=<tenant> SUB=<subject>"; exit 2; }
	$(GATEWAY_COMPOSE) exec -T --index 1 authlimit /authlimit unblock --tenant "$(TENANT)" --sub "$(SUB)"
