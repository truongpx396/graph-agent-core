-- Whether the team answered a stored message (specs/033, docs/RUNTIME_PATTERNS.md 154). The watcher reads the mailbox's own Sent folder (still read-only, `gmail.readonly`) for the
-- threads it sent a message in, and marks the `routed` rows in those threads `replied_at`. The weekly review lists the rows a run was started for that were still not replied to
-- 48 hours after they arrived.
--
-- `thread_id` is the source's thread, filled when a message is fetched; a row stored before this script has none and is never claimed unanswered. `replied_at` is set once.
--
-- Existing deployments: the init run is for a NEW volume only; deploy/shared/appdata-migrate.sh applies this one to an existing database (every `up` and release). Re-runnable.
\connect appdata

ALTER TABLE mail_items ADD COLUMN IF NOT EXISTS thread_id TEXT;
ALTER TABLE mail_items ADD COLUMN IF NOT EXISTS replied_at TIMESTAMPTZ;

-- What each pass asks: the routed rows still waiting for a reply, oldest first.
CREATE INDEX IF NOT EXISTS mail_items_awaiting_reply_idx ON mail_items (tenant, mailbox, received_at) WHERE status = 'routed' AND replied_at IS NULL AND thread_id IS NOT NULL;
