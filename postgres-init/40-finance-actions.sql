-- The finance module's holds: an invoice a person approved the assistant to mark as not to be paid yet (app/domains/finance/store.py), because the rules see it as a later copy of
-- another (`likely_duplicate`) or its vendor asked to be paid elsewhere and nothing has confirmed it (`bank_details_changed`). A hold only ever blocks; nothing here moves money.
--
-- `evidence` backs a claim the rules cannot re-derive: the vendor email behind a bank-details hold (`mail:<id>`), checked to exist and to be filed as vendor billing when it is recorded.
-- `released_*`: who lifted a hold, when and why. A released hold gives up its idempotency key (the code appends `#released-<id>`), so the same invoice can be held again later.
--
-- Exactly once (constitution Principle IV): `tool_call_id` makes one call land once, and `idempotency_key` (derived by code from the kind and the invoice, never chosen by the model)
-- makes the same hold land once however many times it is proposed, so a replayed turn records nothing new. One tenant per row (Principle I).
--
-- Existing deployments: deploy/shared/appdata-migrate.sh applies this one (every `up` and release), and 46-finance-tidy.sql brings an older table to this shape. Re-runnable.
\connect appdata

CREATE TABLE IF NOT EXISTS fin_pending_actions (
    id BIGSERIAL PRIMARY KEY,
    tenant TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('hold_payment')),
    invoice_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    amount NUMERIC(20, 2) NOT NULL CHECK (amount > 0),
    currency TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'released')),
    proposed_by TEXT NOT NULL,
    tool_call_id TEXT UNIQUE,
    idempotency_key TEXT NOT NULL,
    evidence TEXT,
    released_by TEXT,
    released_at TIMESTAMPTZ,
    release_reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant, idempotency_key)
);

-- What the payment run asks: one tenant's open holds.
CREATE INDEX IF NOT EXISTS fin_pending_actions_open_idx ON fin_pending_actions (tenant, status, kind);
