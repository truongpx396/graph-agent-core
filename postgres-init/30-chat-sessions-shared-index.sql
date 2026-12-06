-- A shared conversation is listed by tenant and domain, whoever owns it (specs/031, app/adapters/outbound/postgres/sessions.py::list_shared and list_waiting_shared).
-- The table's other indexes lead with the person, so without this one a team's list would read every person's rows of the tenant.
--
-- Existing deployments: the init run is for a NEW volume only; deploy/shared/appdata-migrate.sh applies this one to an existing database, BEFORE the code that
-- reads it (every `up` and release). Re-runnable.
\connect appdata

CREATE INDEX IF NOT EXISTS chat_sessions_tenant_domain_idx
    ON chat_sessions (tenant, domain, last_active_at DESC);
