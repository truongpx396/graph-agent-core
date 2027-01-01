-- Knowledge pages (specs/039; docs/RETRIEVAL_AND_MODEL_PATTERNS.md 224): facts read out of uploaded documents, the pages a knowledge editor makes of them, and every published
-- version. Plain tables: the links between pages (a shared document, a conflict) are one join away, so no graph extension is needed.
--
-- `kp_documents` is one row per version of a document. `sentences` is its text, numbered by position, because a fact names its sentences and code copies the words. It is also the
-- queue of the reading job: `status` and `lease_until`, taken with FOR UPDATE SKIP LOCKED.
-- `kp_facts.document_id` NULL is a fact a person stated. `quote` is the document's own words. Nothing here is on a page until a person accepts it.
-- `kp_page_versions.lines` is a snapshot, so a published page changes only when it is published again.
-- `audience` is the page's tags as one text ('' = untagged, the team's), so a title is unique among the pages the same people read. NULL would not be compared.
-- Search is rebuilt from here: a page whose `indexed_version` is not its `published_version` is indexed again by the ingest worker.
--
-- Existing deployments: the init run is for a NEW volume only; deploy/shared/appdata-migrate.sh applies this one to an existing database (every `up` and release). Re-runnable.
\connect appdata

CREATE TABLE IF NOT EXISTS kp_documents (
    tenant TEXT NOT NULL,
    id TEXT NOT NULL,
    source TEXT NOT NULL,
    title TEXT NOT NULL,
    domains TEXT[],
    digest TEXT NOT NULL,
    sentences TEXT[] NOT NULL,
    uploaded_by TEXT NOT NULL,
    queued_at TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'reading', 'read', 'failed')),
    attempts INT NOT NULL DEFAULT 0,
    lease_until TIMESTAMPTZ,
    read_at TIMESTAMPTZ,
    superseded_by TEXT,
    replaces TEXT,
    dropped INT NOT NULL DEFAULT 0,
    unread INT NOT NULL DEFAULT 0,
    error TEXT,
    PRIMARY KEY (tenant, id)
);
-- The sentences that begin a line of their own, so the viewer can show paragraphs (pattern 226). Empty for a document kept before this column.
ALTER TABLE kp_documents ADD COLUMN IF NOT EXISTS starts INT[] NOT NULL DEFAULT '{}';
-- One newest version per source, also when two uploads of one file finish at once.
CREATE UNIQUE INDEX IF NOT EXISTS kp_documents_newest_idx ON kp_documents (tenant, source) WHERE superseded_by IS NULL;
CREATE INDEX IF NOT EXISTS kp_documents_queue_idx ON kp_documents (queued_at) WHERE status IN ('waiting', 'reading');

CREATE TABLE IF NOT EXISTS kp_pages (
    tenant TEXT NOT NULL,
    id TEXT NOT NULL,
    title TEXT NOT NULL,
    domains TEXT[],
    audience TEXT NOT NULL,
    question TEXT,
    published_version INT,
    indexed_version INT,
    last_version INT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant, id)
);
CREATE UNIQUE INDEX IF NOT EXISTS kp_pages_title_idx ON kp_pages (tenant, audience, lower(title));
CREATE INDEX IF NOT EXISTS kp_pages_to_index_idx ON kp_pages (updated_at) WHERE published_version IS DISTINCT FROM indexed_version;

CREATE TABLE IF NOT EXISTS kp_facts (
    tenant TEXT NOT NULL,
    id TEXT NOT NULL,
    page_id TEXT NOT NULL,
    document_id TEXT,
    source TEXT,
    statement TEXT NOT NULL,
    quote TEXT,
    sentence INT,
    effective_on DATE,
    said_by TEXT,
    state TEXT NOT NULL CHECK (state IN ('waiting', 'accepted', 'rejected', 'replaced', 'repeat')),
    relation TEXT NOT NULL DEFAULT 'new' CHECK (relation IN ('new', 'same', 'replaces', 'conflicts')),
    other_id TEXT,
    replaced_by TEXT,
    gone BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, page_id) REFERENCES kp_pages (tenant, id) ON DELETE CASCADE,
    CHECK (document_id IS NOT NULL OR said_by IS NOT NULL),
    CHECK (document_id IS NULL OR quote IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS kp_facts_page_idx ON kp_facts (tenant, page_id);
CREATE INDEX IF NOT EXISTS kp_facts_source_idx ON kp_facts (tenant, source);
CREATE INDEX IF NOT EXISTS kp_facts_other_idx ON kp_facts (tenant, other_id) WHERE other_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS kp_page_versions (
    tenant TEXT NOT NULL,
    page_id TEXT NOT NULL,
    version INT NOT NULL,
    title TEXT NOT NULL,
    lines JSONB NOT NULL,
    published_by TEXT NOT NULL,
    published_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    reason TEXT NOT NULL,
    PRIMARY KEY (tenant, page_id, version),
    FOREIGN KEY (tenant, page_id) REFERENCES kp_pages (tenant, id) ON DELETE CASCADE
);

-- Who decided what. Never updated; a row goes only with its fact's document.
CREATE TABLE IF NOT EXISTS kp_decisions (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant TEXT NOT NULL,
    fact_id TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('accept', 'reject', 'reopen')),
    decided_by TEXT NOT NULL,
    decided_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS kp_decisions_fact_idx ON kp_decisions (tenant, fact_id);
