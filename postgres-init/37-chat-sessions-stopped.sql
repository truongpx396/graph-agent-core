-- Why a conversation's last turn ended before it finished (specs/034, Part 5): `timeout`, `cancelled` or `error`, and NULL when it answered or paused. Written by the
-- same statement that settles `approval_waiting` at the end of every turn (`SessionStore.set_turn_end`), so it costs no extra write. A system run has nobody watching
-- its stream: without this, a run that timed out looked like one that had nothing to say (docs/RUNTIME_PATTERNS.md 163).
--
-- Existing deployments: the init run is for a NEW volume only; deploy/shared/appdata-migrate.sh applies this one to an existing database (every `up` and release). Re-runnable.
\connect appdata

ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS stopped TEXT;
