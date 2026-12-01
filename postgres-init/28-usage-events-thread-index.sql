-- One conversation's own usage (GET /chat/sessions/{thread_id}/context, the web client's context panel), read after each turn. Without this the
-- read walks every event the person has.
--
-- thread_id ALONE, although every read is scoped to a tenant and a person too: a thread id is selective by itself, and an index led by the tenant drew
-- the always-on daily cap's read (tenant, occurred_at) away from its own.
--
-- text_pattern_ops: a conversation's delegated runs are found by prefix (`<thread_id>:subagent:...`, LIKE), which an index in the database's
-- collation cannot serve. It serves `=` too.
--
-- Not CONCURRENTLY: appdata-migrate runs under lock_timeout, and a concurrent build that gives up leaves an INVALID index that IF NOT EXISTS then
-- skips for good. A plain build holds back event writes while it runs (a write waits; it is not lost), once.
--
-- Applied to an existing database by `up` and a release (deploy/shared/appdata-migrate.sh). A database without usage_events (19 was never applied)
-- is left alone, so this cannot stop the app from starting.
\connect appdata

DO $$
BEGIN
    IF to_regclass('usage_events') IS NOT NULL THEN
        CREATE INDEX IF NOT EXISTS usage_events_conversation_idx ON usage_events (thread_id text_pattern_ops);
    END IF;
END $$;
