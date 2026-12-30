-- The kinds of model call the meter records (app/agent/cost/usage_events.py::KINDS) gain `mail_classify` and `memory_suggestions`. The mail classifier was metered in the code and
-- refused here and there, so what it spent counted towards no cap (docs/COST_GOVERNANCE.md). The list is a CHECK on `usage_events.kind` (19-usage-events.sql), and re-running the
-- table's own script does not replace a CHECK.
--
-- This script holds the CURRENT list and is edited in place when it grows (41-mail-category-vendor-billing.sql says why). It changes nothing when the table already has this list, and
-- validates apart from adding, so an `up` neither scans a large table each time nor stops writes to it while it does.
--
-- Existing deployments: deploy/shared/appdata-migrate.sh applies this one (every `up` and release).
\connect appdata

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'usage_events'::regclass AND conname = 'usage_events_kind_check' AND pg_get_constraintdef(oid) LIKE '%memory_suggestions%'
    ) THEN
        ALTER TABLE usage_events DROP CONSTRAINT IF EXISTS usage_events_kind_check;
        ALTER TABLE usage_events ADD CONSTRAINT usage_events_kind_check
            CHECK (kind IN ('chat', 'followups', 'compaction', 'subagent', 'embedding', 'cron', 'mail_classify', 'memory_suggestions')) NOT VALID;
    END IF;
END $$;
ALTER TABLE usage_events VALIDATE CONSTRAINT usage_events_kind_check;
