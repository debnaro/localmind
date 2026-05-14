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
