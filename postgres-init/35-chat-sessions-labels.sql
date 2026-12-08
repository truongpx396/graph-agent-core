-- A system run's labels on its conversation (specs/034, Part 4): the web client tags the run's row with them ("Suspected attack", "Urgent"), so a person sees what it
-- is about before opening it. They come only from the closed vocabulary the API checks (`app/core/system_runs.py` LABELS), never from what the event's source wrote, and
-- are written once, by the insert that creates the conversation. A person's own conversation has none.
--
-- Existing deployments: the init run is for a NEW volume only; deploy/shared/appdata-migrate.sh applies this one to an existing database (every `up` and release). Re-runnable.
\connect appdata

ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS labels TEXT[] NOT NULL DEFAULT '{}';
