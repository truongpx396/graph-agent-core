-- The payment runs the finance module prepared (app/domains/finance/payment_run.py, app/domains/finance/store.py, docs/TOOL_PATTERNS.md 198).
--
-- `fin_payment_runs`: one bank file, named by a digest of exactly the payments in it (so preparing the same set twice is one run), who prepared it, the day it asks the bank to execute, where the file
-- was put in the object store, and what was LEFT OUT with the reason (`left_out`, as JSON: kept so a person can see later why an invoice was not in it).
-- `fin_payment_run_lines`: the payments in the file, one row each, with the invoice, the account written and the end-to-end id the bank will show on its statement. An invoice in a run that is still
-- waiting for the bank is not paid again by the next run, which is what this table is read for. Nothing here moves money: a person uploads the file and the client's signatory approves it in the bank.
--
-- Existing deployments: deploy/shared/appdata-migrate.sh applies this one (every `up` and release). Re-runnable. One tenant per row (Principle I).
\connect appdata

CREATE TABLE IF NOT EXISTS fin_payment_runs (
    tenant TEXT NOT NULL,
    id TEXT NOT NULL,
    prepared_by TEXT NOT NULL,
    prepared_at TIMESTAMPTZ NOT NULL,
    execute_on DATE NOT NULL,
    file_key TEXT NOT NULL,
    left_out JSONB NOT NULL DEFAULT '[]',
    PRIMARY KEY (tenant, id)
);

CREATE TABLE IF NOT EXISTS fin_payment_run_lines (
    tenant TEXT NOT NULL,
    run_id TEXT NOT NULL,
    n INTEGER NOT NULL CHECK (n > 0),
    invoice_id TEXT NOT NULL,
    invoice_number TEXT NOT NULL,
    vendor TEXT NOT NULL,
    payee TEXT NOT NULL,
    account TEXT NOT NULL CHECK (account <> ''),
    amount NUMERIC(20, 2) NOT NULL CHECK (amount > 0),
    currency TEXT NOT NULL,
    end_to_end_id TEXT NOT NULL,
    PRIMARY KEY (tenant, run_id, n),
    FOREIGN KEY (tenant, run_id) REFERENCES fin_payment_runs (tenant, id)
);

-- What the next run asks: one tenant's lines by invoice, newest runs first.
CREATE INDEX IF NOT EXISTS fin_payment_run_lines_invoice_idx ON fin_payment_run_lines (tenant, invoice_id);
