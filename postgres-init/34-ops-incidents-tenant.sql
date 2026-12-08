-- Incidents belong to a tenant (specs/034, docs/ACCESS_PATTERNS.md 155). 10-ops-incidents.sql left the tenant out on purpose: an incident was about this deployment's own
-- telemetry, which has no tenant. The mail incident playbook (specs/033) then made incidents out of a tenant's customer mail, with its references and sender domains in the
-- detail, and `list_recent_incidents` read every row: one tenant's ops people could read another tenant's mail-driven incidents.
--
-- Every write now names the tenant and every read and resolve filters on it. A row written before this script has no tenant and is shown to NO tenant (fail closed). An
-- operator who knows whose it was assigns it:  UPDATE ops_incidents SET tenant = '<tenant>' WHERE tenant IS NULL AND id IN (...);
--
-- Existing deployments: the init run is for a NEW volume only; deploy/shared/appdata-migrate.sh applies this one to an existing database (every `up` and release). Re-runnable.
\connect appdata

ALTER TABLE ops_incidents ADD COLUMN IF NOT EXISTS tenant TEXT;

-- What every read asks: one tenant's incidents, newest first, optionally of one status.
CREATE INDEX IF NOT EXISTS ops_incidents_tenant_status_created_idx ON ops_incidents (tenant, status, created_at DESC);
