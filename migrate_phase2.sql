ALTER TABLE thoughts
    ADD COLUMN IF NOT EXISTS ingested_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS content_hash TEXT,
    ADD COLUMN IF NOT EXISTS external_updated_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS ingest_status TEXT NOT NULL DEFAULT 'captured';

UPDATE thoughts
SET ingested_at = COALESCE(ingested_at, created_at),
    content_hash = COALESCE(content_hash, encode(digest(content_raw, 'sha256'), 'hex'))
WHERE ingested_at IS NULL OR content_hash IS NULL;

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

CREATE INDEX IF NOT EXISTS thoughts_checksum_source_idx
    ON thoughts (checksum, source);

CREATE INDEX IF NOT EXISTS thoughts_source_source_ref_idx
    ON thoughts (source, source_ref)
    WHERE source_ref IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS thoughts_source_source_ref_uidx
    ON thoughts (source, source_ref)
    WHERE source_ref IS NOT NULL;

-- HNSW index for fast approximate nearest-neighbour search.
-- Run this AFTER the initial bulk Obsidian sync, not before.
-- Building on a populated table is faster than incremental inserts with the index live.
CREATE INDEX IF NOT EXISTS thoughts_embedding_hnsw_idx
    ON thoughts
    USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);
