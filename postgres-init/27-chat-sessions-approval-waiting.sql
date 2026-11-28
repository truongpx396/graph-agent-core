-- Which conversations may be waiting for a person (RUNTIME_PATTERNS.md 123; app/agent/runtime/inbox.py). `GET /chat/approvals` reads the checkpoints of these
-- only, instead of those of the 50 most recently active conversations, which left out a pause behind 50 newer ones.
--
-- NULL: not looked at yet; its checkpoint is read once and the answer recorded. TRUE: a run started on it or paused, and none has ended without a pause
-- since. FALSE: no pause. The checkpoint stays the record of the pause: this only says which ones to read.
--
-- No default on purpose. A row nothing has marked (one from before this column, one written by an older build, one whose mark was lost) is looked at, not
-- taken for idle. After rolling back to an older build and forward again, have every conversation looked at once more:
--   UPDATE chat_sessions SET approval_waiting = NULL;
--
-- Existing deployments: this runs on a NEW volume only. Apply it to an existing one BEFORE the code that reads it (idempotent):
--   docker compose ... exec -T postgres psql -U langfuse -d postgres -f /docker-entrypoint-initdb.d/27-chat-sessions-approval-waiting.sql
\connect appdata

ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS approval_waiting BOOLEAN;

CREATE INDEX IF NOT EXISTS chat_sessions_approval_waiting_idx
    ON chat_sessions (tenant, principal) WHERE approval_waiting IS NOT FALSE;
