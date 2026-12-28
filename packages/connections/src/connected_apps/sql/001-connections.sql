-- Connected apps (packages/connections, specs/038 data-model.md): a person's or a team's own accounts, and what happened to them.
--
--   ca_connections        one row per account connected to one app by one person (scope 'personal', owner set) or for the team (scope 'team',
--                         no owner). The credential is SEALED by the package (connected_apps/vault.py) before it reaches this table; no key
--                         is ever in SQL. Connecting the same account again updates its row (the first unique index), and at most one row per
--                         person per app, and one per team per app, is the one a call uses (the second, partial, index).
--   ca_connection_events  the audit trail: who connected, renamed, chose or removed what, and refresh or revoke failures. It never holds a
--                         secret or a provider's response body, and it outlives the connection it is about.
--
-- Every row carries its tenant and every statement the package runs filters on it (constitution Principle I).
--
-- This file is the package's (packages/connections/src/connected_apps/sql/001-connections.sql). The agent app keeps a byte-equal copy as
-- postgres-init/50-connected-apps.sql for a new volume (tests/core/test_connections_package_copies.py), and deploy/shared/appdata-migrate.sh
-- applies it to an existing database on every `up` and release. Another host runs `python -m connected_apps.migrate`. Re-runnable.
\connect appdata

CREATE TABLE IF NOT EXISTS ca_connections (
    id UUID PRIMARY KEY,
    tenant TEXT NOT NULL CHECK (tenant <> ''),
    app TEXT NOT NULL CHECK (app <> ''),
    scope TEXT NOT NULL CHECK (scope IN ('personal', 'team')),
    owner TEXT NULL CHECK (owner <> ''),
    provider_account_id TEXT NOT NULL CHECK (provider_account_id <> ''),
    display_name TEXT NOT NULL CHECK (char_length(display_name) <= 200),
    label TEXT NULL CHECK (char_length(label) BETWEEN 1 AND 60),
    granted_scopes TEXT[] NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'needs_reconnect')),
    in_use BOOLEAN NOT NULL DEFAULT false,
    sealed_secret BYTEA NOT NULL,
    secret_key_id TEXT NOT NULL,
    sealed_access_token BYTEA NULL,
    access_expires_at TIMESTAMPTZ NULL,
    created_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_used_at TIMESTAMPTZ NULL,
    CONSTRAINT ca_connections_owner_matches_scope CHECK ((scope = 'personal') = (owner IS NOT NULL))
);

-- The same account connected again by the same person (or again for the team) is one row: connected_apps/store.py's upsert names exactly
-- these columns and this expression in its ON CONFLICT, which is how Postgres finds the index.
CREATE UNIQUE INDEX IF NOT EXISTS ca_connections_account_key
    ON ca_connections (tenant, app, scope, (COALESCE(owner, '')), provider_account_id);

-- One connection in use per person per app, and one per team per app.
CREATE UNIQUE INDEX IF NOT EXISTS ca_connections_one_in_use
    ON ca_connections (tenant, app, scope, (COALESCE(owner, ''))) WHERE in_use;

-- The Connected tab and the Apps page's counts: a person's own rows and the team's.
CREATE INDEX IF NOT EXISTS ca_connections_tenant_owner ON ca_connections (tenant, owner);

CREATE TABLE IF NOT EXISTS ca_connection_events (
    id BIGSERIAL PRIMARY KEY,
    tenant TEXT NOT NULL CHECK (tenant <> ''),
    connection_id UUID NULL,
    app TEXT NOT NULL,
    scope TEXT NOT NULL CHECK (scope IN ('personal', 'team')),
    owner TEXT NULL,
    actor TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('connected', 'reconnected', 'renamed', 'chosen', 'disconnected', 'revoke_failed', 'refresh_refused')),
    at TIMESTAMPTZ NOT NULL DEFAULT now(),
    detail TEXT NULL CHECK (char_length(detail) <= 200)
);

CREATE INDEX IF NOT EXISTS ca_connection_events_tenant_connection ON ca_connection_events (tenant, connection_id, at);
