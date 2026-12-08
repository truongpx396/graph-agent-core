-- What an answer showed while it ran: its steps, how long it worked and what its model calls used (docs/CHANNEL_PATTERNS.md 167; app/agent/runtime/trails.py).
-- Written once per answer when its turn ends, so a reopened conversation shows the same "Worked for" line and usage footer the live page did. The trail is the
-- conversation's, not one person's: everyone who may read the conversation sees it, so the key has no principal. `message_id` '' is the turn still open at an
-- approval pause; its resume adds to it and files it under the answer.
--
-- Existing deployments: the init run is for a NEW volume only; deploy/shared/appdata-migrate.sh applies this one to an existing database (every `up` and release). Re-runnable.
\connect appdata

CREATE TABLE IF NOT EXISTS answer_trails (
    tenant TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    trail JSONB NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant, thread_id, message_id)
);
