-- Notices: what the team channel told a tenant, kept for the web client (specs/034, Part 4; docs/CHANNEL_PATTERNS.md 161). Every post that names a tenant is one row:
-- the mail watcher's alerts and digest, a team run waiting or cancelled, escalations, handoffs and incidents. The text is what was posted, which for the watcher is closed
-- words and references only (specs/033). Kept 30 days: each new row deletes its tenant's older ones.
--
-- Who may read one is decided by the API with the tenant in the statement (constitution Principle I): a reader or approver of the notice's domain, or of any shared
-- domain for a notice with none (the mailbox's own).
--
-- Existing deployments: the init run is for a NEW volume only; deploy/shared/appdata-migrate.sh applies this one to an existing database (every `up` and release). Re-runnable.
\connect appdata

CREATE TABLE IF NOT EXISTS team_notices (
    id BIGSERIAL PRIMARY KEY,
    tenant TEXT NOT NULL,
    domain TEXT,
    channel TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('info', 'critical')),
    text TEXT NOT NULL,
    thread_id TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- What the list and the cleanup ask: one tenant's notices, newest first.
CREATE INDEX IF NOT EXISTS team_notices_tenant_created_idx ON team_notices (tenant, created_at DESC);
