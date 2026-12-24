-- What the payment-batch screen checks a batch against and keeps (app/domains/finance/rules/payment_screen.py, app/domains/finance/store.py, docs/TOOL_PATTERNS.md 190).
--
-- `fin_vendor_accounts`: the accounts a vendor is paid on, normalized (no spaces or hyphens, capitals). `last_paid` is the last day a SAFE batch paid the vendor on it (a batch that
-- passed every check, so an account an attacker slipped into one flagged batch never becomes "the one we always use"); `verified_on` and `verified_by` are a person confirming it with the
-- vendor by phone on a number the books already held. The agent has no tool that writes this table: an email, a chat message and a model never change where a vendor is paid.
--
-- `fin_payment_batches`: a batch a person submitted for the team to look at (the lines as read, the rows that could not be read, and the digest that names exactly that file). The screen itself
-- writes nothing; this is what a system run reads, so the agent never receives a path or a file.
--
-- Existing deployments: deploy/shared/appdata-migrate.sh applies this one (every `up` and release). Re-runnable. One tenant per row (Principle I).
\connect appdata

CREATE TABLE IF NOT EXISTS fin_vendor_accounts (
    tenant TEXT NOT NULL,
    vendor TEXT NOT NULL,
    account TEXT NOT NULL CHECK (account <> ''),
    last_paid DATE,
    verified_on DATE,
    verified_by TEXT,
    first_seen TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant, vendor, account)
);

CREATE TABLE IF NOT EXISTS fin_payment_batches (
    tenant TEXT NOT NULL,
    id TEXT NOT NULL,
    submitted_by TEXT NOT NULL,
    submitted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    lines JSONB NOT NULL,
    unread JSONB NOT NULL DEFAULT '[]',
    PRIMARY KEY (tenant, id)
);
