-- A conversation a system run started is the team's, not one person's (specs/032, docs/ACCESS_PATTERNS.md 143). `shared` is set when the row is CREATED, by the
-- system-run route alone, and never changed after: a person's own conversation in the same domain stays private even when the domain has roles named for it.
--
-- FALSE for every row that exists: nothing becomes visible to anyone by running this. An older build ignores the column.
--
-- Existing deployments: the init run is for a NEW volume only; deploy/shared/appdata-migrate.sh applies this one to an existing database, BEFORE the code that
-- reads it (every `up` and release). Re-runnable.
\connect appdata

ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS shared BOOLEAN NOT NULL DEFAULT FALSE;

-- The expiry job (scripts/jobs/expire_system_runs.py) and the caps read the team's rows by tenant and owner; a partial index keeps it to those.
CREATE INDEX IF NOT EXISTS chat_sessions_shared_idx
    ON chat_sessions (tenant, principal, last_active_at DESC) WHERE shared;
