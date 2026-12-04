-- Where a tenant's critical notices go (specs/029; docs/CHANNEL_PATTERNS.md 137): one row per connector, today only Slack's incoming webhook. The page "Connectors" in the web
-- client writes it; the team channel (app/adapters/outbound/notify/team_channel.py) reads it when a domain agent posts an escalation, a handoff or an incident.
--
-- `secret` is the webhook URL: a bearer credential for one Slack channel. It is write-only through the API (a list shows only `right(secret, 4)`), is never logged, and is read
-- back in two places, the delivery query and the test button's lookup. It is NOT encrypted at rest (no key management exists in this app yet); it has the exposure of every other credential this database holds.
-- `domains` empty means every domain. Every row carries its tenant and every statement filters on it (constitution Principle I).
--
-- Existing deployments: the init run is for a NEW volume only; deploy/shared/appdata-migrate.sh applies this one to an existing database (every `up` and release).
\connect appdata

CREATE TABLE IF NOT EXISTS notification_connectors (
    tenant TEXT NOT NULL,
    id TEXT NOT NULL,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    secret TEXT NOT NULL,
    domains TEXT[] NOT NULL DEFAULT '{}',
    enabled BOOLEAN NOT NULL DEFAULT true,
    created_by TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant, id)
);
