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
