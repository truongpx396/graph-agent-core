-- The finance module's ledger: what the payment-control assistant reads (app/domains/finance/store.py). Vendors' names, ERP invoices, cleaned bank lines and the rows that could not be
-- read, one tenant each (constitution Principle I): every table carries `tenant` and every statement names it. The agent has no write tool over any of it; the importers (statement files,
-- the ERP's bill export) add what is new and delete nothing, so running one again converges on the same rows.
--
-- Money is NUMERIC, never a float: reconciliation compares amounts for equality. Amounts stay positive: which way money moved is `direction`, so a flipped sign cannot turn a refund
-- into a payment. `account` is the bank account a line was posted on (an importer qualifies the bank's line id with it, so the key stays the id). A vendor's credit note (QuickBooks's
-- VendorCredit) is an invoice row of kind `credit_note`: never matched to a payment and never counted as owed. `issued` and `due` are the ERP's own dates, null where it has none.
--
-- Existing deployments: the init run is for a NEW volume only; deploy/shared/appdata-migrate.sh applies this one to an existing database (every `up` and release), and
-- 46-finance-tidy.sql adds the columns a volume older than them lacks. Re-runnable.
\connect appdata

CREATE TABLE IF NOT EXISTS fin_vendor_names (
    tenant TEXT NOT NULL,
    vendor TEXT NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (tenant, name)
);

CREATE TABLE IF NOT EXISTS fin_invoices (
    tenant TEXT NOT NULL,
    id TEXT NOT NULL,
    vendor TEXT NOT NULL,
    number TEXT NOT NULL,
    amount NUMERIC(20, 2) NOT NULL CHECK (amount > 0),
    currency TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'invoice' CHECK (kind IN ('invoice', 'credit_note')),
    issued DATE,
    due DATE,
    PRIMARY KEY (tenant, id)
);

CREATE TABLE IF NOT EXISTS fin_bank_lines (
    tenant TEXT NOT NULL,
    id TEXT NOT NULL,
    posted DATE NOT NULL,
    amount NUMERIC(20, 2) NOT NULL CHECK (amount > 0),
    currency TEXT NOT NULL,
    memo TEXT NOT NULL,
    counterparty TEXT NOT NULL,
    direction TEXT NOT NULL DEFAULT 'out' CHECK (direction IN ('out', 'in')),
    account TEXT NOT NULL DEFAULT 'main',
    PRIMARY KEY (tenant, id)
);

-- What a period's reconciliation asks: one tenant's lines up to a day, oldest first.
CREATE INDEX IF NOT EXISTS fin_bank_lines_tenant_posted_idx ON fin_bank_lines (tenant, posted, id);

-- Rows a bank or the ERP sent that could not be read (no amount, a date that is not a day). Kept so an answer can say "2 rows excluded" and why.
CREATE TABLE IF NOT EXISTS fin_rejected_rows (
    tenant TEXT NOT NULL,
    id TEXT NOT NULL,
    source TEXT NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (tenant, id)
);
