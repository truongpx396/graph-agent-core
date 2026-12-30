-- Facts the assistant suggests remembering after a conversation (docs/RETRIEVAL_AND_MODEL_PATTERNS.md 223; app/agent/runtime/memory_suggestions.py). A row here is a question to
-- one person, never a memory: nothing recalls it and no prompt holds it. The memory is written to the vector store when that person says yes.
--
-- `said`: the words of theirs the fact was taken from, shown beside it. `id` is also the id of the memory it becomes, so saying yes twice writes one. A dismissed row stays, so the
-- same fact is not suggested again. `memory_looks` is when a conversation was last read for facts and up to which message. Both go with their conversation; a memory that was
-- saved does not.
--
-- Existing deployments: the init run is for a NEW volume only; deploy/shared/appdata-migrate.sh applies this one to an existing database (every `up` and release). Re-runnable.
\connect appdata

CREATE TABLE IF NOT EXISTS memory_suggestions (
    tenant TEXT NOT NULL,
    id TEXT NOT NULL,
    principal TEXT NOT NULL,
    domain TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    fact TEXT NOT NULL,
    said TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'saved', 'dismissed')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant, id)
);

-- One conversation's open ones (its page), and one person's latest (what not to suggest again).
CREATE INDEX IF NOT EXISTS memory_suggestions_thread_idx ON memory_suggestions (tenant, thread_id);
CREATE INDEX IF NOT EXISTS memory_suggestions_person_idx ON memory_suggestions (tenant, principal, created_at DESC);

CREATE TABLE IF NOT EXISTS memory_looks (
    tenant TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    looked_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    read_up_to TEXT,
    PRIMARY KEY (tenant, thread_id)
);
