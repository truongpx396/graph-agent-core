-- What a callback is checked against, and the callbacks themselves (app/domains/finance/store.py, app/domains/finance/rules/callback.py, docs/TOOL_PATTERNS.md 196).
--
-- `fin_vendor_contacts`: the phone numbers and email addresses the ERP's vendor list gave, each with when it first appeared. A callback goes only to a number that was on file before the vendor's
-- email arrived, and one added after the tenant's first load (`baseline` false) must also be old enough: changing a vendor's phone and then asking to change its bank account is one attack in two
-- steps. Nothing is deleted when a vendor list stops naming a number: the history is what the check reads. The agent has no tool that writes this table.
--
-- `fin_callbacks`: a person's record of a phone call about one email: which number, who called, what the vendor said (`confirmed`). Several may exist for one email and the latest decides.
-- Exactly once (Principle IV): `tool_call_id` makes one call land once and `idempotency_key` (built by code from the email, the person, the number and the answer) makes the same record land once.
-- One tenant per row (Principle I).
--
-- Existing deployments: deploy/shared/appdata-migrate.sh applies this one (every `up` and release). Re-runnable.
\connect appdata

CREATE TABLE IF NOT EXISTS fin_vendor_contacts (
    tenant TEXT NOT NULL,
    vendor TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('phone', 'email')),
    value TEXT NOT NULL CHECK (value <> ''),
    first_seen TIMESTAMPTZ NOT NULL,
    baseline BOOLEAN NOT NULL DEFAULT false,
    PRIMARY KEY (tenant, vendor, kind, value)
);

CREATE TABLE IF NOT EXISTS fin_callbacks (
    id BIGSERIAL PRIMARY KEY,
    tenant TEXT NOT NULL,
    mail_id TEXT NOT NULL,
    vendor TEXT NOT NULL,
    phone TEXT NOT NULL,
    called_by TEXT NOT NULL,
    called_at TIMESTAMPTZ NOT NULL,
    confirmed BOOLEAN NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    tool_call_id TEXT UNIQUE,
    idempotency_key TEXT NOT NULL,
    UNIQUE (tenant, idempotency_key)
);

-- What a release asks: one tenant's callbacks for one email, oldest first.
CREATE INDEX IF NOT EXISTS fin_callbacks_mail_idx ON fin_callbacks (tenant, mail_id, id);
