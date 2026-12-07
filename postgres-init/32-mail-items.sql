-- The team mailbox's tables (specs/033). One row per message the watcher has seen, and one cursor per mailbox.
--
-- `mail_items` is keyed `(tenant, mailbox, message_id)`: a message is stored once however often it is read again (a rerun, a lost cursor, an overlapping time-window
-- scan), which is what makes the watcher safe to run twice (constitution Principle IV). `status` moves forward only and the code changes it by compare-and-set
-- (`UPDATE ... WHERE status = <the one it read>`): new -> ready -> routed, or new -> alerted | unplaced | skipped. A row inserted by the cursor's page has only its
-- id (`fetched_at` NULL): an id in the table is a message still to fetch, so the cursor can move on before a single body is read.
--
-- `body` is the message's plain text, bounded by the watcher (MAIL_BODY_MAX_CHARS) and deleted with its row after MAIL_RETENTION_DAYS. It is stored so that no worker holds
-- a mailbox credential: the agent's read tool reads this row, never the provider. Attachments are only named (`attachments`: name, type, size). Every statement filters on
-- the tenant (Principle I).
--
-- Existing deployments: the init run is for a NEW volume only; deploy/shared/appdata-migrate.sh applies this one to an existing database (every `up` and release). Re-runnable.
\connect appdata

CREATE TABLE IF NOT EXISTS mail_cursors (
    tenant TEXT NOT NULL,
    mailbox TEXT NOT NULL,
    history_cursor TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant, mailbox)
);

CREATE TABLE IF NOT EXISTS mail_items (
    tenant TEXT NOT NULL,
    mailbox TEXT NOT NULL,
    message_id TEXT NOT NULL,
    seq BIGSERIAL,  -- the order the source listed them in: `created_at` is one value for a whole page
    status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'ready', 'routed', 'alerted', 'unplaced', 'skipped')),
    fetched_at TIMESTAMPTZ,
    received_at TIMESTAMPTZ,
    sender TEXT NOT NULL DEFAULT '',
    sender_domain TEXT NOT NULL DEFAULT '',
    reply_to TEXT,
    subject TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    body_truncated BOOLEAN NOT NULL DEFAULT FALSE,
    attachments JSONB NOT NULL DEFAULT '[]'::jsonb,
    risk TEXT CHECK (risk IN ('clean', 'suspicious', 'hostile')),
    flags TEXT[] NOT NULL DEFAULT '{}',
    category TEXT CHECK (category IN ('complaint', 'outage', 'lead', 'other')),
    labels TEXT[] NOT NULL DEFAULT '{}',
    route_domain TEXT,
    route_playbook TEXT,
    reason TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_at TIMESTAMPTZ,
    PRIMARY KEY (tenant, mailbox, message_id)
);

-- What a pass reads: the rows still to fetch, decide or start, oldest first.
CREATE INDEX IF NOT EXISTS mail_items_open_idx ON mail_items (tenant, mailbox, status, seq) WHERE status IN ('new', 'ready');
-- "How many like this in the last day" (the agent's count tool) and the two sender checks.
CREATE INDEX IF NOT EXISTS mail_items_category_idx ON mail_items (tenant, category, received_at) WHERE fetched_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS mail_items_sender_idx ON mail_items (tenant, sender_domain, received_at) WHERE fetched_at IS NOT NULL;
-- Retention.
CREATE INDEX IF NOT EXISTS mail_items_received_idx ON mail_items (tenant, mailbox, received_at);
