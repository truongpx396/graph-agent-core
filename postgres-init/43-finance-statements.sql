-- Bank statements (app/domains/finance/rules/statements.py).
--
-- `fin_statements`: what a bank said an account opened and closed with over some days. A statement is imported only when its lines explain the difference exactly (the check is code,
-- `statement_refusal`); this row is the proof it was checked, and one for the same account and last day cannot be replaced by a different one.
--
-- Existing deployments: deploy/shared/appdata-migrate.sh applies this one (every `up` and release). Re-runnable.
\connect appdata

CREATE TABLE IF NOT EXISTS fin_statements (
    tenant TEXT NOT NULL,
    account TEXT NOT NULL,
    currency TEXT NOT NULL,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL CHECK (period_end >= period_start),
    opening NUMERIC(20, 2) NOT NULL,
    closing NUMERIC(20, 2) NOT NULL,
    line_count INTEGER NOT NULL CHECK (line_count >= 0),
    imported_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant, account, period_end)
);
