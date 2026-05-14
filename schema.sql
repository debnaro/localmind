CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS thoughts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    content_raw TEXT NOT NULL,
    content_clean TEXT,
    note_type TEXT NOT NULL DEFAULT 'thought',
    source TEXT NOT NULL DEFAULT 'manual',
    source_ref TEXT,
    tags TEXT[] NOT NULL DEFAULT '{}',
    metadata JSONB NOT NULL DEFAULT '{}',
    sensitivity TEXT NOT NULL DEFAULT 'S0',
    is_read_only BOOLEAN NOT NULL DEFAULT FALSE,
    checksum TEXT,
    content_hash TEXT,
    embedding vector(768),
    ingested_at TIMESTAMPTZ,
    external_updated_at TIMESTAMPTZ,
    ingest_status TEXT NOT NULL DEFAULT 'captured',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS thoughts_created_at_idx
    ON thoughts (created_at DESC);

CREATE INDEX IF NOT EXISTS thoughts_note_type_idx
    ON thoughts (note_type);

CREATE INDEX IF NOT EXISTS thoughts_source_idx
    ON thoughts (source);

CREATE INDEX IF NOT EXISTS thoughts_sensitivity_idx
    ON thoughts (sensitivity);

CREATE INDEX IF NOT EXISTS thoughts_tags_idx
    ON thoughts USING GIN (tags);

CREATE INDEX IF NOT EXISTS thoughts_metadata_idx
    ON thoughts USING GIN (metadata);

CREATE INDEX IF NOT EXISTS thoughts_checksum_source_idx
    ON thoughts (checksum, source);

CREATE INDEX IF NOT EXISTS thoughts_source_source_ref_idx
    ON thoughts (source, source_ref)
    WHERE source_ref IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS thoughts_source_source_ref_uidx
    ON thoughts (source, source_ref)
    WHERE source_ref IS NOT NULL;

-- HNSW index for fast approximate nearest-neighbour search.
-- Build AFTER initial bulk load: drop+recreate if adding to a populated table.
-- m=16, ef_construction=64 is a solid default for a personal knowledge base.
CREATE INDEX IF NOT EXISTS thoughts_embedding_hnsw_idx
    ON thoughts
    USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

CREATE TABLE IF NOT EXISTS brain_state (
    key TEXT PRIMARY KEY,
    value JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS audit_log (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    event_type TEXT NOT NULL,
    actor TEXT NOT NULL,
    actor_source TEXT NOT NULL,
    source TEXT NOT NULL,
    note_id UUID,
    details JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS audit_log_created_at_idx
    ON audit_log (created_at DESC);

CREATE INDEX IF NOT EXISTS audit_log_source_idx
    ON audit_log (source);

CREATE INDEX IF NOT EXISTS audit_log_note_id_idx
    ON audit_log (note_id);

CREATE TABLE IF NOT EXISTS brain_tasks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    project TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    priority INTEGER NOT NULL DEFAULT 3,
    assignee TEXT,
    tags TEXT[] NOT NULL DEFAULT '{}',
    metadata JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    closed_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS brain_tasks_status_idx
    ON brain_tasks (status);

CREATE INDEX IF NOT EXISTS brain_tasks_project_idx
    ON brain_tasks (project);

CREATE INDEX IF NOT EXISTS brain_tasks_priority_idx
    ON brain_tasks (priority);

CREATE INDEX IF NOT EXISTS brain_tasks_tags_idx
    ON brain_tasks USING GIN (tags);

CREATE TABLE IF NOT EXISTS brain_task_links (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    from_task_id UUID NOT NULL REFERENCES brain_tasks(id) ON DELETE CASCADE,
    to_task_id UUID NOT NULL REFERENCES brain_tasks(id) ON DELETE CASCADE,
    link_type TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (from_task_id, to_task_id, link_type)
);

CREATE INDEX IF NOT EXISTS brain_task_links_from_idx
    ON brain_task_links (from_task_id);

CREATE INDEX IF NOT EXISTS brain_task_links_to_idx
    ON brain_task_links (to_task_id);

CREATE TABLE IF NOT EXISTS brain_task_note_links (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id UUID NOT NULL REFERENCES brain_tasks(id) ON DELETE CASCADE,
    note_id UUID NOT NULL REFERENCES thoughts(id) ON DELETE CASCADE,
    link_type TEXT NOT NULL DEFAULT 'relates_to',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (task_id, note_id, link_type)
);

CREATE INDEX IF NOT EXISTS brain_task_note_links_task_idx
    ON brain_task_note_links (task_id);

CREATE INDEX IF NOT EXISTS brain_task_note_links_note_idx
    ON brain_task_note_links (note_id);

CREATE TABLE IF NOT EXISTS brain_note_links (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    from_note_id UUID NOT NULL REFERENCES thoughts(id) ON DELETE CASCADE,
    to_note_id UUID REFERENCES thoughts(id) ON DELETE CASCADE,
    target_type TEXT NOT NULL DEFAULT 'note',
    target_ref TEXT,
    link_type TEXT NOT NULL DEFAULT 'relates_to',
    strength REAL NOT NULL DEFAULT 1.0,
    reason TEXT NOT NULL DEFAULT '',
    created_by TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (
        (target_type = 'note' AND to_note_id IS NOT NULL AND target_ref IS NULL)
        OR
        (target_type <> 'note' AND to_note_id IS NULL AND target_ref IS NOT NULL)
    )
);

CREATE UNIQUE INDEX IF NOT EXISTS brain_note_links_note_uidx
    ON brain_note_links (from_note_id, to_note_id, link_type)
    WHERE target_type = 'note';

CREATE UNIQUE INDEX IF NOT EXISTS brain_note_links_external_uidx
    ON brain_note_links (from_note_id, target_type, target_ref, link_type)
    WHERE target_type <> 'note';

CREATE INDEX IF NOT EXISTS brain_note_links_from_idx
    ON brain_note_links (from_note_id);

CREATE INDEX IF NOT EXISTS brain_note_links_to_idx
    ON brain_note_links (to_note_id);

CREATE INDEX IF NOT EXISTS brain_note_links_target_idx
    ON brain_note_links (target_type, target_ref);

INSERT INTO brain_state (key, value) VALUES
    ('focus', '{"current": "", "projects": [], "updated": ""}'),
    ('goals', '{"long_term": [], "mid_term": [], "short_term": [], "updated": ""}')
ON CONFLICT (key) DO NOTHING;
