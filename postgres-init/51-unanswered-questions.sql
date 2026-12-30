-- Questions an assistant could not answer (docs/RETRIEVAL_AND_MODEL_PATTERNS.md 222; app/agent/runtime/unanswered.py): what the people who keep the knowledge base read to
-- see which document is missing. Written when a turn ends without an answer, or when a person marks an answer not helpful; only in a domain the operator named
-- (UNANSWERED_QUESTION_DOMAINS). The question is masked and cut before it gets here.
--
-- `principal` is there to count people and is never shown. `question_key` is the question's words, normalised and sorted, so two wordings of one question meet. `settled_at`:
-- a knowledge editor said it is dealt with; the same question asked later is a new row, so it comes back by itself. Rows go with their conversation, and after
-- UNANSWERED_QUESTION_DAYS.
--
-- Existing deployments: the init run is for a NEW volume only; deploy/shared/appdata-migrate.sh applies this one to an existing database (every `up` and release). Re-runnable.
\connect appdata

CREATE TABLE IF NOT EXISTS unanswered_questions (
    tenant TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    principal TEXT NOT NULL,
    domain TEXT NOT NULL,
    question TEXT NOT NULL,
    question_key TEXT NOT NULL,
    searched_for TEXT,
    reason TEXT NOT NULL CHECK (reason IN ('nothing_found', 'incomplete', 'not_helpful')),
    asked_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    settled_at TIMESTAMPTZ,
    PRIMARY KEY (tenant, thread_id, message_id)
);

-- What the list, the settling and the cleanup ask: one tenant's questions by age.
CREATE INDEX IF NOT EXISTS unanswered_questions_tenant_asked_idx ON unanswered_questions (tenant, asked_at DESC);
