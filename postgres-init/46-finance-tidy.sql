-- Brings a finance schema made by an older volume to the shape 39, 40 and 43 now create, and removes what the module no longer has (docs/TOOL_PATTERNS.md 193).
--
-- Removed: the month sign-off (`fin_periods`, `fin_period_events`): closing a month is the ERP's own closing date, and a second one beside it was a second place for the same fact.
-- The posted match (`post_match` rows, status `done`, `bank_line_id`, `completed_*`): the books record a match when it is made there, so the module only ever holds.
-- Added where missing: the ledger's direction, account, kind and dates, and a hold's evidence and release, which older volumes got from scripts since folded into 39 and 40.
-- A hold's idempotency key loses the `:-` the dropped bank line left in it, so a hold recorded before this and one proposed after it are the same key.
--
-- Existing deployments: deploy/shared/appdata-migrate.sh applies this one (every `up` and release). Re-runnable: every step is IF EXISTS / IF NOT EXISTS, or changes no row the second time.
-- A new volume runs it too and finds nothing to do.
\connect appdata

BEGIN;

ALTER TABLE fin_bank_lines ADD COLUMN IF NOT EXISTS direction TEXT NOT NULL DEFAULT 'out' CHECK (direction IN ('out', 'in'));
ALTER TABLE fin_bank_lines ADD COLUMN IF NOT EXISTS account TEXT NOT NULL DEFAULT 'main';
ALTER TABLE fin_invoices ADD COLUMN IF NOT EXISTS kind TEXT NOT NULL DEFAULT 'invoice' CHECK (kind IN ('invoice', 'credit_note'));
ALTER TABLE fin_invoices ADD COLUMN IF NOT EXISTS issued DATE;
ALTER TABLE fin_invoices ADD COLUMN IF NOT EXISTS due DATE;

ALTER TABLE fin_pending_actions ADD COLUMN IF NOT EXISTS evidence TEXT;
ALTER TABLE fin_pending_actions ADD COLUMN IF NOT EXISTS released_by TEXT;
ALTER TABLE fin_pending_actions ADD COLUMN IF NOT EXISTS released_at TIMESTAMPTZ;
ALTER TABLE fin_pending_actions ADD COLUMN IF NOT EXISTS release_reason TEXT;

DELETE FROM fin_pending_actions WHERE kind <> 'hold_payment';
ALTER TABLE fin_pending_actions DROP COLUMN IF EXISTS bank_line_id;
ALTER TABLE fin_pending_actions DROP COLUMN IF EXISTS completed_by;
ALTER TABLE fin_pending_actions DROP COLUMN IF EXISTS completed_at;
ALTER TABLE fin_pending_actions DROP COLUMN IF EXISTS completed_ref;
UPDATE fin_pending_actions SET idempotency_key = regexp_replace(idempotency_key, ':-(#|$)', '\1') WHERE idempotency_key ~ ':-(#|$)';
ALTER TABLE fin_pending_actions DROP CONSTRAINT IF EXISTS fin_pending_actions_kind_check;
ALTER TABLE fin_pending_actions ADD CONSTRAINT fin_pending_actions_kind_check CHECK (kind IN ('hold_payment'));
ALTER TABLE fin_pending_actions DROP CONSTRAINT IF EXISTS fin_pending_actions_status_check;
ALTER TABLE fin_pending_actions ADD CONSTRAINT fin_pending_actions_status_check CHECK (status IN ('open', 'released'));

DROP TABLE IF EXISTS fin_period_events;
DROP TABLE IF EXISTS fin_periods;

COMMIT;
