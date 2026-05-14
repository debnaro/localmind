import asyncio
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import core


class _AcquireContext:
    def __init__(self, conn):
        self.conn = conn

    async def __aenter__(self):
        return self.conn

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakePool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        return _AcquireContext(self.conn)


class _FakeExistingConn:
    def __init__(self, existing_row):
        self.existing_row = existing_row
        self.fetchrow_calls = []

    async def fetchrow(self, query, *params):
        self.fetchrow_calls.append((query, params))
        return self.existing_row


class _FakeCaptureConn:
    def __init__(self):
        self.fetchrow_calls = []
        self.execute_calls = []

    async def fetchrow(self, query, *params):
        self.fetchrow_calls.append((query, params))
        if "WHERE checksum = $1 AND source = $2" in query:
            return None
        if "WHERE source = $1 AND source_ref = $2" in query:
            return None
        if "RETURNING id, created_at" in query:
            return {"id": "created-note", "created_at": core.utc_now()}
        if "RETURNING id, created_at, xmax = 0 AS inserted" in query:
            return {"id": "created-note", "created_at": core.utc_now(), "inserted": True}
        return None

    async def execute(self, query, *params):
        self.execute_calls.append((query, params))


class _FakeRetryConn:
    def __init__(self, rows):
        self.rows = rows
        self.fetch_calls = []
        self.execute_calls = []

    async def fetch(self, query, *params):
        self.fetch_calls.append((query, params))
        return self.rows

    async def execute(self, query, *params):
        self.execute_calls.append((query, params))


class _FakeBacklogConn:
    def __init__(self):
        self.fetch_calls = []
        self.fetchval_calls = []

    async def fetch(self, query, *params):
        self.fetch_calls.append((query, params))
        return [{"source": "obsidian", "ingest_status": "embedding_failed", "count": 3}]

    async def fetchval(self, query, *params):
        self.fetchval_calls.append((query, params))
        return 3


class _FakeUpdateTagsConn:
    def __init__(self):
        self.execute_calls = []
        self.updated_tags = None

    async def fetchrow(self, query, *params):
        if "SELECT id, tags, is_read_only" in query:
            return {
                "id": "note-1",
                "tags": ["conway", "memory", "weekly_observations"],
                "is_read_only": False,
            }
        if "UPDATE thoughts" in query:
            self.updated_tags = params[1]
            now = core.utc_now()
            return {
                "id": "note-1",
                "content_raw": "raw",
                "content_clean": "clean",
                "note_type": "conway_memory",
                "source": "mcp",
                "source_ref": "week-1",
                "tags": params[1],
                "metadata": {},
                "sensitivity": "S0",
                "is_read_only": False,
                "created_at": now,
                "updated_at": now,
                "ingested_at": now,
                "external_updated_at": None,
                "ingest_status": "captured",
            }
        return None

    async def execute(self, query, *params):
        self.execute_calls.append((query, params))


class _FakeNoteLinkConn:
    def __init__(self):
        self.fetchrow_calls = []
        self.fetch_calls = []
        self.execute_calls = []

    async def fetchrow(self, query, *params):
        self.fetchrow_calls.append((query, params))
        now = core.utc_now()
        if "INSERT INTO brain_note_links" in query:
            if "'note', NULL" in query:
                return {
                    "id": "link-1",
                    "from_note_id": params[0],
                    "to_note_id": params[1],
                    "target_type": "note",
                    "target_ref": None,
                    "link_type": params[2],
                    "strength": params[3],
                    "reason": params[4],
                    "created_by": params[5],
                    "created_at": now,
                }
            return {
                "id": "link-2",
                "from_note_id": params[0],
                "to_note_id": None,
                "target_type": params[1],
                "target_ref": params[2],
                "link_type": params[3],
                "strength": params[4],
                "reason": params[5],
                "created_by": params[6],
                "created_at": now,
            }
        return None

    async def fetch(self, query, *params):
        self.fetch_calls.append((query, params))
        now = core.utc_now()
        return [
            {
                "id": "link-1",
                "from_note_id": "from-note",
                "to_note_id": "to-note",
                "target_type": "note",
                "target_ref": None,
                "link_type": "supports",
                "strength": 0.8,
                "reason": "same decision",
                "created_by": "codex",
                "created_at": now,
                "from_source_ref": "from.md",
                "from_preview": "From note body",
                "to_source_ref": "to.md",
                "to_preview": "To note body",
            }
        ]

    async def execute(self, query, *params):
        self.execute_calls.append((query, params))


class _FakeCompactionConn:
    def __init__(self):
        self.execute_calls = []
        self.fetch_calls = []
        self.fetchval_calls = []
        now = core.utc_now()
        self.rows = [
            {
                "id": "00000000-0000-4000-8000-000000000001",
                "content_raw": "BTC setup note about sweep and liquidity.",
                "content_clean": "BTC setup note about sweep and liquidity.",
                "note_type": "thought",
                "source": "telegram",
                "source_ref": "telegram:1",
                "tags": [],
                "metadata": {},
                "created_at": now,
            },
            {
                "id": "00000000-0000-4000-8000-000000000002",
                "content_raw": "Sleep and fasting note.",
                "content_clean": "Sleep and fasting note.",
                "note_type": "thought",
                "source": "telegram",
                "source_ref": "telegram:2",
                "tags": [],
                "metadata": {},
                "created_at": now,
            },
        ]

    async def fetch(self, query, *params):
        self.fetch_calls.append((query, params))
        if "GROUP BY source, note_type" in query:
            return [{"source": "telegram", "note_type": "thought", "count": 2, "oldest_created_at": core.utc_now(), "newest_created_at": core.utc_now()}]
        return self.rows

    async def fetchval(self, query, *params):
        self.fetchval_calls.append((query, params))
        return 2

    async def execute(self, query, *params):
        self.execute_calls.append((query, params))


class _FakeSourceQualityConn:
    async def fetch(self, query, *params):
        if "GROUP BY source, note_type" in query:
            return [{"source": "obsidian", "note_type": "note", "count": 10}]
        if "FROM thoughts" in query and "GROUP BY source" in query:
            now = core.utc_now()
            return [
                {
                    "source": "obsidian",
                    "total": 10,
                    "missing_embeddings": 2,
                    "recent": 3,
                    "promoted": 1,
                    "high_signal": 1,
                    "needs_review": 0,
                    "archived": 1,
                    "latest_created_at": now,
                }
            ]
        if "FROM audit_log" in query:
            now = core.utc_now()
            return [
                {
                    "event_type": "note.embedding_failed",
                    "source": "obsidian",
                    "note_id": None,
                    "details": {"error": "ollama"},
                    "created_at": now,
                }
            ]
        return []


class CoreTests(unittest.TestCase):
    def test_is_attachment_wrapper_note_detects_wrapper_without_body(self):
        wrapper = (
            "# project attachment.pdf\n\n"
            "## Prilohy\n\n"
            "- [[Prilohy/project attachment.pdf--123/file.pdf]]\n"
        )
        self.assertTrue(core.is_attachment_wrapper_note(wrapper))

    def test_is_attachment_wrapper_note_keeps_real_note_with_attachments(self):
        real_note = (
            "# Vystavba aktuálne\n\n"
            "Treba zavolať pánovi Markovičovi a dohodnúť ďalší krok.\n\n"
            "## Prilohy\n\n"
            "- [[Prilohy/Vystavba--123/fotka.jpg]]\n"
        )
        self.assertFalse(core.is_attachment_wrapper_note(real_note))

    def test_dedupe_note_rows_prefers_cleaner_source_ref(self):
        rows = [
            {
                "id": "a",
                "content_hash": "same",
                "source_ref": "Inbox/Nezaradene/Ide├ílny z├íkazn├¡k.md",
            },
            {
                "id": "b",
                "content_hash": "same",
                "source_ref": "Inbox/Nezaradene/Ideálny zákazník.md",
            },
        ]

        deduped = core.dedupe_note_rows(rows)

        self.assertEqual(len(deduped), 1)
        self.assertEqual(deduped[0]["source_ref"], "Inbox/Nezaradene/Ideálny zákazník.md")

    def test_cleanup_result_rows_filters_obsidian_noise_even_in_mixed_results(self):
        rows = [
            {
                "id": "obs-good",
                "source": "obsidian",
                "source_ref": "Inbox/project launch plan.md",
                "content_hash": "hash-good",
                "content_raw": "# project launch plan\n\nShip the first public release.",
            },
            {
                "id": "obs-wrapper",
                "source": "obsidian",
                "source_ref": "Inbox/project attachment.pdf.md",
                "content_hash": "hash-wrapper",
                "content_raw": "# project attachment.pdf\n\n## Prilohy\n\n- [[Prilohy/project attachment.pdf--123/file.pdf]]\n",
            },
            {
                "id": "obs-bad-dup",
                "source": "obsidian",
                "source_ref": "Inbox/Nezaradene/Vystavba aktu├ílne.md",
                "content_hash": "hash-dup",
                "content_raw": "# Vystavba aktuálne\n\nObsah",
            },
            {
                "id": "obs-good-dup",
                "source": "obsidian",
                "source_ref": "Inbox/Nezaradene/Vystavba aktuálne.md",
                "content_hash": "hash-dup",
                "content_raw": "# Vystavba aktuálne\n\nObsah",
            },
            {
                "id": "telegram",
                "source": "telegram",
                "source_ref": "chat:1",
                "content_hash": "hash-telegram",
                "content_raw": "telegram note",
            },
        ]

        cleaned = core.cleanup_result_rows(rows, limit=10)
        cleaned_ids = [row["id"] for row in cleaned]

        self.assertEqual(cleaned_ids, ["obs-good", "obs-good-dup", "telegram"])

    def test_rerank_search_rows_prefers_lexical_matches_for_short_query(self):
        rows = [
            {
                "id": "good",
                "source": "obsidian",
                "source_ref": "Inbox/project launch plan.md",
                "metadata": {"obsidian_file_name": "project launch plan.md", "frontmatter": {"title": "project launch plan"}},
                "content_raw": "# project launch plan\n\nShip the first public release.",
                "similarity": 0.844,
            },
            {
                "id": "semantic-only",
                "source": "obsidian",
                "source_ref": "Inbox/Apatia.md",
                "metadata": {"obsidian_file_name": "Apatia.md", "frontmatter": {"title": "Apatia"}},
                "content_raw": "# Apatia mladych ludi- preco by som mal nieco robit?",
                "similarity": 0.567,
            },
            {
                "id": "another-semantic-only",
                "source": "obsidian",
                "source_ref": "Inbox/Vystavba.md",
                "metadata": {"obsidian_file_name": "Vystavba.md", "frontmatter": {"title": "Vystavba"}},
                "content_raw": "# Vystavba aktuálne-2.11.2015\n\nObsah",
                "similarity": 0.547,
            },
        ]

        reranked = core.rerank_search_rows(rows, "project", limit=5)

        self.assertEqual(reranked[0]["id"], "good")

    def test_rerank_search_rows_prefers_exact_root_note_title(self):
        rows = [
            {
                "id": "root",
                "source": "obsidian",
                "source_ref": "Project Final.md",
                "metadata": {"obsidian_file_name": "Project Final.md", "frontmatter": {}},
                "content_raw": "# Project Final\n\nProject Final 12345",
                "similarity": 0.42,
            },
            {
                "id": "semantic-noise",
                "source": "obsidian",
                "source_ref": "Inbox/Blog vdaky.md",
                "metadata": {"obsidian_file_name": "Blog vdaky.md", "frontmatter": {}},
                "content_raw": "# Blog vďaky",
                "similarity": 1.0,
            },
        ]

        reranked = core.rerank_search_rows(rows, "Project Final", limit=5)

        self.assertEqual([row["id"] for row in reranked[:1]], ["root"])

    def test_rerank_search_rows_matches_without_diacritics(self):
        rows = [
            {
                "id": "sleep",
                "source": "obsidian",
                "source_ref": "Deep sleep.md",
                "metadata": {"obsidian_file_name": "Deep sleep.md", "frontmatter": {}},
                "content_raw": "# Déep sleep\n\nBody",
                "similarity": 0.51,
            },
            {
                "id": "noise",
                "source": "obsidian",
                "source_ref": "Inbox/Hex.md",
                "metadata": {"obsidian_file_name": "Hex.md", "frontmatter": {}},
                "content_raw": "# Hex",
                "similarity": 0.61,
            },
        ]

        reranked = core.rerank_search_rows(rows, "Deep sleep", limit=5)

        self.assertEqual(reranked[0]["id"], "sleep")

    def test_embedding_input_text_trims_long_notes_but_not_queries_aggressively(self):
        long_text = "word " * 5000
        trimmed_note = core.embedding_input_text(long_text)
        trimmed_query = core.embedding_input_text("Project Final", is_query=True)

        self.assertLessEqual(len(trimmed_note), core.MAX_EMBEDDING_NOTE_CHARS)
        self.assertEqual(trimmed_query, "Project Final")

    def test_update_note_tags_adds_and_removes_tags(self):
        async def run():
            conn = _FakeUpdateTagsConn()
            original_init_db_pool = core.init_db_pool
            original_record_audit = core.record_audit

            async def fake_init_db_pool():
                return _FakePool(conn)

            audit_mock = AsyncMock()

            try:
                core.init_db_pool = fake_init_db_pool
                core.record_audit = audit_mock
                result = await core.update_note_tags(
                    "00000000-0000-0000-0000-000000000001",
                    add_tags=["archived", "conway"],
                    remove_tags=["weekly_observations"],
                )
            finally:
                core.init_db_pool = original_init_db_pool
                core.record_audit = original_record_audit

            self.assertEqual(result["tags"], ["conway", "memory", "archived"])
            self.assertEqual(conn.updated_tags, ["conway", "memory", "archived"])
            audit_mock.assert_awaited()

        asyncio.run(run())

    def test_update_note_promotion_promotes_and_removes_review_tags(self):
        async def run():
            original_update_note_tags = core.update_note_tags
            original_init_db_pool = core.init_db_pool
            original_record_audit = core.record_audit
            captured = {}

            async def fake_update(note_id, add_tags=None, remove_tags=None):
                captured.update({"note_id": note_id, "add_tags": add_tags, "remove_tags": remove_tags})
                return {"id": note_id, "source": "mcp", "tags": ["promoted", "high_signal"]}

            try:
                core.update_note_tags = fake_update
                core.init_db_pool = AsyncMock(return_value=_FakePool(_FakeRetryConn([])))
                core.record_audit = AsyncMock()
                result = await core.update_note_promotion("note-1", status="promoted", reason="important")
            finally:
                core.update_note_tags = original_update_note_tags
                core.init_db_pool = original_init_db_pool
                core.record_audit = original_record_audit

            self.assertEqual(result["tags"], ["promoted", "high_signal"])
            self.assertEqual(captured["add_tags"], ["promoted", "high_signal"])
            self.assertEqual(captured["remove_tags"], ["needs_review", "archived"])

        asyncio.run(run())

    def test_format_conway_memory_atom_validates_and_formats(self):
        content = core.format_conway_memory_atom(
            content="The user tends to enter early after a sweep move.",
            category="trading",
            confidence="high",
            evidence="Repeated in weekly review.",
        )

        self.assertIn("Category: trading", content)
        self.assertIn("Confidence: high", content)
        self.assertIn("Evidence:", content)

        with self.assertRaises(ValueError):
            core.format_conway_memory_atom(content="x", category="unknown")

    def test_task_parsers_and_prime_markdown(self):
        self.assertEqual(core.parse_task_status("open"), "open")
        self.assertEqual(core.parse_task_link_type("blocked_by"), "blocked_by")
        self.assertEqual(core.parse_task_note_link_type("decision"), "decision")
        self.assertEqual(core.parse_note_link_type("contradicts"), "contradicts")
        self.assertEqual(core.parse_note_link_target_type("project"), "project")
        self.assertEqual(core.parse_note_link_direction("incoming"), "incoming")

        with self.assertRaises(ValueError):
            core.parse_task_status("todo")
        with self.assertRaises(ValueError):
            core.parse_note_link_type("maybe_related")

        markdown = core.format_prime_markdown(
            {
                "project": "LocalMind",
                "generated_at": "2026-05-13T10:00:00+00:00",
                "focus": {"current": "Ship task graph"},
                "ready_tasks": [
                    {
                        "id": "task-1",
                        "title": "Implement prime",
                        "project": "LocalMind",
                        "status": "open",
                        "priority": 1,
                        "assignee": None,
                    }
                ],
                "in_progress_tasks": [],
                "blocked_tasks": [],
                "recent_decisions": [],
                "memory_digests": [{"id": "digest-1", "content": "# Memory Digest: telegram:thought"}],
                "source_quality": {"sources": [{"source": "mcp", "total": 10, "recent": 2, "missing_embeddings": 0}]},
            }
        )

        self.assertIn("# LocalMind Prime: LocalMind", markdown)
        self.assertIn("Implement prime", markdown)
        self.assertIn("Memory Digest", markdown)
        self.assertIn("missing_embeddings=0", markdown)

        self.assertEqual(core.focus_text({"current": {"text": "Ship public release", "sub": []}}), "Ship public release")
        self.assertEqual(core.focus_text({"current": "{'sub': [], 'text': 'Ship public release'}"}), "Ship public release")

    def test_link_notes_supports_note_and_project_targets(self):
        async def run():
            conn = _FakeNoteLinkConn()
            original_init_db_pool = core.init_db_pool
            original_record_audit = core.record_audit
            original_actor = core.actor_name
            try:
                core.init_db_pool = AsyncMock(return_value=_FakePool(conn))
                core.record_audit = AsyncMock()
                core.actor_name = lambda default="system": "codex"

                note_link = await core.link_notes(
                    "00000000-0000-4000-8000-000000000001",
                    to_note_id="00000000-0000-4000-8000-000000000002",
                    link_type="supports",
                    strength=0.8,
                    reason="supports decision",
                )
                project_link = await core.link_notes(
                    "00000000-0000-4000-8000-000000000001",
                    target_type="project",
                    target_ref="LocalMind",
                    link_type="relates_to",
                )
            finally:
                core.init_db_pool = original_init_db_pool
                core.record_audit = original_record_audit
                core.actor_name = original_actor

            self.assertEqual(note_link["link_type"], "supports")
            self.assertEqual(note_link["to_note_id"], "00000000-0000-4000-8000-000000000002")
            self.assertEqual(project_link["target_type"], "project")
            self.assertEqual(project_link["target_ref"], "LocalMind")

        asyncio.run(run())

    def test_build_memory_digest_markdown_groups_topics(self):
        conn = _FakeCompactionConn()
        content = core.build_memory_digest_markdown(
            source="telegram",
            note_type="thought",
            older_than_days=60,
            rows=conn.rows,
        )

        self.assertIn("# Memory Digest: telegram:thought", content)
        self.assertIn("### trading", content)
        self.assertIn("### health", content)
        self.assertIn("Raw Note IDs", content)

    def test_compaction_backlog_counts_old_uncompacted_notes(self):
        async def run():
            conn = _FakeCompactionConn()
            original_init_db_pool = core.init_db_pool
            try:
                core.init_db_pool = AsyncMock(return_value=_FakePool(conn))
                result = await core.compaction_backlog(older_than_days=60, source="telegram", note_type="thought")
            finally:
                core.init_db_pool = original_init_db_pool

            self.assertEqual(result["total"], 2)
            self.assertEqual(result["by_source_type"][0]["source"], "telegram")
            self.assertIn("NOT ('compacted' = ANY(tags))", conn.fetch_calls[0][0])

        asyncio.run(run())

    def test_compact_notes_creates_digest_and_marks_raw_notes(self):
        async def run():
            conn = _FakeCompactionConn()
            original_init_db_pool = core.init_db_pool
            original_capture_note = core.capture_note
            original_record_audit = core.record_audit
            captured = {}

            async def fake_capture_note(**kwargs):
                captured.update(kwargs)
                return {"id": "digest-note", "status": "created"}

            try:
                core.init_db_pool = AsyncMock(return_value=_FakePool(conn))
                core.capture_note = fake_capture_note
                core.record_audit = AsyncMock()
                result = await core.compact_notes(source="telegram", note_type="thought", older_than_days=60, limit=10)
            finally:
                core.init_db_pool = original_init_db_pool
                core.capture_note = original_capture_note
                core.record_audit = original_record_audit

            self.assertEqual(result["digest_id"], "digest-note")
            self.assertEqual(result["selected"], 2)
            self.assertEqual(captured["note_type"], "memory_digest")
            self.assertIn("digest_source:telegram", captured["tags"])
            self.assertIn("compacted_by:digest-note", conn.execute_calls[0][1][1])

        asyncio.run(run())

    def test_list_note_links_returns_previews(self):
        async def run():
            conn = _FakeNoteLinkConn()
            original_init_db_pool = core.init_db_pool
            try:
                core.init_db_pool = AsyncMock(return_value=_FakePool(conn))
                links = await core.list_note_links(
                    "00000000-0000-4000-8000-000000000001",
                    direction="incoming",
                    link_type="supports",
                    limit=5,
                )
            finally:
                core.init_db_pool = original_init_db_pool

            self.assertEqual(links[0]["link_type"], "supports")
            self.assertEqual(links[0]["to_note"]["source_ref"], "to.md")
            self.assertIn("l.to_note_id = $1::uuid", conn.fetch_calls[0][0])

        asyncio.run(run())

    def test_source_quality_report_summarizes_sources(self):
        async def run():
            original_init_db_pool = core.init_db_pool
            try:
                core.init_db_pool = AsyncMock(return_value=_FakePool(_FakeSourceQualityConn()))
                result = await core.source_quality_report(days=7)
            finally:
                core.init_db_pool = original_init_db_pool

            self.assertEqual(result["window_days"], 7)
            self.assertEqual(result["sources"][0]["source"], "obsidian")
            self.assertEqual(result["sources"][0]["missing_embeddings"], 2)
            self.assertEqual(result["sources"][0]["note_types"][0]["note_type"], "note")
            self.assertEqual(result["latest_errors"][0]["event_type"], "note.embedding_failed")

        asyncio.run(run())

    def test_embedding_note_input_candidates_progressively_shorten(self):
        long_text = "word " * 5000

        candidates = core.embedding_note_input_candidates(long_text)

        self.assertGreaterEqual(len(candidates), 3)
        self.assertLessEqual(len(candidates[0]), 8000)
        self.assertLessEqual(len(candidates[1]), 4000)
        self.assertLessEqual(len(candidates[2]), 2000)
        self.assertEqual(len(set(candidates)), len(candidates))

    def test_get_note_embedding_retries_with_shorter_candidate(self):
        async def run():
            attempted_lengths = []
            original_get_embedding = core.get_embedding
            try:
                async def flaky_embedding(text):
                    attempted_lengths.append(len(text))
                    if len(text) > 4000:
                        raise RuntimeError("too long")
                    return [0.1, 0.2, 0.3]

                core.get_embedding = flaky_embedding
                embedding, used_chars = await core.get_note_embedding("word " * 5000)
            finally:
                core.get_embedding = original_get_embedding

            self.assertEqual(embedding, [0.1, 0.2, 0.3])
            self.assertLessEqual(attempted_lengths[0], 8000)
            self.assertLessEqual(attempted_lengths[1], 4000)
            self.assertGreater(attempted_lengths[0], attempted_lengths[1])
            self.assertLessEqual(used_chars, 4000)

        asyncio.run(run())

    def test_capture_note_returns_unchanged_before_embedding(self):
        async def run():
            existing = {"id": "note-1", "content_hash": core.sha256_text("same content")}
            conn = _FakeExistingConn(existing)
            original_init_db_pool = core.init_db_pool
            original_get_embedding = core.get_embedding
            try:
                core.init_db_pool = AsyncMock(return_value=_FakePool(conn))

                async def fail_if_called(_text):
                    raise AssertionError("get_embedding should not be called for unchanged source_ref content")

                core.get_embedding = fail_if_called

                result = await core.capture_note(
                    content="same content",
                    note_type="note",
                    source="obsidian",
                    source_ref="Inbox/example.md",
                    ingest_status="synced",
                )
            finally:
                core.init_db_pool = original_init_db_pool
                core.get_embedding = original_get_embedding

            self.assertEqual(result["status"], "unchanged")
            self.assertEqual(result["id"], "note-1")
            self.assertEqual(len(conn.fetchrow_calls), 1)

        asyncio.run(run())

    def test_capture_note_rejects_invalid_note_type(self):
        async def run():
            original_init_db_pool = core.init_db_pool
            try:
                core.init_db_pool = AsyncMock(return_value=object())
                with self.assertRaises(ValueError):
                    await core.capture_note(
                        content="hello",
                        note_type="bad type with spaces",
                        source="manual",
                    )
            finally:
                core.init_db_pool = original_init_db_pool

        asyncio.run(run())

    def test_capture_note_persists_without_embedding_when_ollama_fails(self):
        async def run():
            conn = _FakeCaptureConn()
            original_init_db_pool = core.init_db_pool
            original_get_note_embedding = core.get_note_embedding
            try:
                core.init_db_pool = AsyncMock(return_value=_FakePool(conn))

                async def broken_note_embedding(_text):
                    raise RuntimeError("ollama down")

                core.get_note_embedding = broken_note_embedding

                result = await core.capture_note(
                    content="Decision note content",
                    note_type="decision",
                    source="manual",
                    ingest_status="captured",
                )
            finally:
                core.init_db_pool = original_init_db_pool
                core.get_note_embedding = original_get_note_embedding

            self.assertEqual(result["status"], "created")
            insert_query, insert_params = conn.fetchrow_calls[1]
            self.assertIn("INSERT INTO thoughts", insert_query)
            self.assertEqual(insert_params[13], "embedding_failed")
            self.assertIsNone(insert_params[11])
            audit_queries = [params for query, params in conn.execute_calls if "INSERT INTO audit_log" in query]
            self.assertEqual(len(audit_queries), 2)
            self.assertEqual(audit_queries[1][0], "note.embedding_failed")

        asyncio.run(run())

    def test_retry_missing_embeddings_updates_embedding_and_status(self):
        async def run():
            rows = [
                {
                    "id": "retry-1",
                    "source": "obsidian",
                    "source_ref": "02 Oblasti/example.md",
                    "content_raw": "Raw content",
                    "content_clean": "Clean content",
                    "ingest_status": "embedding_failed",
                }
            ]
            conn = _FakeRetryConn(rows)
            original_init_db_pool = core.init_db_pool
            original_get_note_embedding = core.get_note_embedding
            try:
                core.init_db_pool = AsyncMock(return_value=_FakePool(conn))

                async def good_note_embedding(_text):
                    return [0.1, 0.2, 0.3], 4000

                core.get_note_embedding = good_note_embedding
                result = await core.retry_missing_embeddings(limit=10, source="obsidian")
            finally:
                core.init_db_pool = original_init_db_pool
                core.get_note_embedding = original_get_note_embedding

            self.assertEqual(result["selected"], 1)
            self.assertEqual(result["succeeded"], 1)
            self.assertEqual(result["failed"], 0)
            update_calls = [params for query, params in conn.execute_calls if "UPDATE thoughts" in query]
            self.assertEqual(update_calls[0][2], "synced")

        asyncio.run(run())

    def test_retry_missing_embeddings_marks_failure_without_duplication(self):
        async def run():
            rows = [
                {
                    "id": "retry-2",
                    "source": "manual",
                    "source_ref": None,
                    "content_raw": "Raw content",
                    "content_clean": "Clean content",
                    "ingest_status": "captured",
                }
            ]
            conn = _FakeRetryConn(rows)
            original_init_db_pool = core.init_db_pool
            original_get_note_embedding = core.get_note_embedding
            try:
                core.init_db_pool = AsyncMock(return_value=_FakePool(conn))

                async def bad_note_embedding(_text):
                    raise RuntimeError("still broken")

                core.get_note_embedding = bad_note_embedding
                result = await core.retry_missing_embeddings(limit=10)
            finally:
                core.init_db_pool = original_init_db_pool
                core.get_note_embedding = original_get_note_embedding

            self.assertEqual(result["selected"], 1)
            self.assertEqual(result["succeeded"], 0)
            self.assertEqual(result["failed"], 1)
            update_calls = [params for query, params in conn.execute_calls if "UPDATE thoughts" in query]
            self.assertEqual(update_calls[0][0], "retry-2")

        asyncio.run(run())

    def test_retry_missing_embeddings_ignores_empty_content(self):
        async def run():
            conn = _FakeRetryConn([])
            original_init_db_pool = core.init_db_pool
            try:
                core.init_db_pool = AsyncMock(return_value=_FakePool(conn))
                result = await core.retry_missing_embeddings(limit=10, source="obsidian")
            finally:
                core.init_db_pool = original_init_db_pool

            self.assertEqual(result["selected"], 0)
            query, _params = conn.fetch_calls[0]
            self.assertIn("coalesce(length(btrim(content_clean)), 0) > 0", query)

        asyncio.run(run())

    def test_embedding_backlog_ignores_empty_content(self):
        async def run():
            conn = _FakeBacklogConn()
            original_init_db_pool = core.init_db_pool
            try:
                core.init_db_pool = AsyncMock(return_value=_FakePool(conn))
                result = await core.embedding_backlog(source="obsidian")
            finally:
                core.init_db_pool = original_init_db_pool

            self.assertEqual(result["total"], 3)
            fetch_query, _ = conn.fetch_calls[0]
            fetchval_query, _ = conn.fetchval_calls[0]
            self.assertIn("coalesce(length(btrim(content_clean)), 0) > 0", fetch_query)
            self.assertIn("coalesce(length(btrim(content_clean)), 0) > 0", fetchval_query)

        asyncio.run(run())

    def test_format_decision_note_uses_expected_sections(self):
        content = core.format_decision_note(
            title="Use retry batch",
            context="Embeddings fail intermittently.",
            decision="Retry after ingest.",
            why="Avoid missing notes.",
            next_step="Monitor backlog.",
        )
        self.assertIn("# Use retry batch", content)
        self.assertIn("## Context", content)
        self.assertIn("## Decision", content)
        self.assertIn("## Why", content)
        self.assertIn("## Next", content)

    def test_make_json_safe_serializes_dates(self):
        payload = {
            "day": date(2026, 4, 15),
            "nested": {"items": [date(2026, 4, 16)]},
        }

        result = core.make_json_safe(payload)

        self.assertEqual(result["day"], "2026-04-15")
        self.assertEqual(result["nested"]["items"][0], "2026-04-16")

    def test_sync_obsidian_notes_skips_bad_yaml_and_continues(self):
        async def run():
            with tempfile.TemporaryDirectory() as tmpdir:
                vault = Path(tmpdir)
                inbox = vault / "Inbox"
                daily = vault / "Daily Notes"
                omi = vault / "Omi"
                other = vault / "Other"
                inbox.mkdir()
                daily.mkdir()
                omi.mkdir()
                other.mkdir()

                (inbox / "good.md").write_text(
                    "---\n"
                    "tags:\n"
                    "  - alpha\n"
                    "note_type: note\n"
                    "---\n"
                    "Good note body\n",
                    encoding="utf-8",
                )
                (inbox / "bad.md").write_text(
                    "---\n"
                    "tags: [broken\n"
                    "---\n"
                    "Bad note body\n",
                    encoding="utf-8",
                )
                (daily / "2026-04-03.md").write_text(
                    "---\n"
                    "tags: [daily]\n"
                    "---\n"
                    "Daily note body\n",
                    encoding="utf-8",
                )
                (omi / "Memories.md").write_text(
                    "# Memories\n\nOmi memory body\n",
                    encoding="utf-8",
                )
                (inbox / "dated-frontmatter.md").write_text(
                    "---\n"
                    "due: 2026-04-15\n"
                    "---\n"
                    "Dated note body\n",
                    encoding="utf-8",
                )
                (inbox / "attachment-wrapper.md").write_text(
                    "# project attachment.pdf\n\n"
                    "## Prilohy\n\n"
                    "- [[Prilohy/project attachment.pdf--123/file.pdf]]\n",
                    encoding="utf-8",
                )
                (other / "ignored.md").write_text("Ignore me\n", encoding="utf-8")

                original_vault_path = core.SETTINGS.obsidian_vault_path
                original_capture_note = core.capture_note
                captured_refs = []

                async def fake_capture_note(**kwargs):
                    captured_refs.append(kwargs["source_ref"])
                    return {"id": kwargs["source_ref"], "status": "created"}

                try:
                    object.__setattr__(core.SETTINGS, "obsidian_vault_path", str(vault))
                    core.capture_note = fake_capture_note
                    result = await core.sync_obsidian_notes()
                finally:
                    object.__setattr__(core.SETTINGS, "obsidian_vault_path", original_vault_path)
                    core.capture_note = original_capture_note

            self.assertEqual(result["processed"], 5)
            self.assertEqual(result["created"], 5)
            self.assertEqual(result["updated"], 0)
            self.assertEqual(result["unchanged"], 0)
            self.assertEqual(result["skipped"], 1)
            self.assertEqual(result["ignored"], 0)
            self.assertCountEqual(
                captured_refs,
                [
                    "Daily Notes/2026-04-03.md",
                    "Inbox/good.md",
                    "Inbox/attachment-wrapper.md",
                    "Inbox/dated-frontmatter.md",
                    "Omi/Memories.md",
                ],
            )
            self.assertEqual(len(result["failed_files"]), 1)
            self.assertEqual(result["failed_files"][0]["path"], "Inbox/bad.md")
            self.assertIn("Invalid YAML frontmatter", result["failed_files"][0]["error"])
            self.assertEqual(result["ignored_files"], [])
            self.assertNotIn("Other/ignored.md", result["indexed_files"])

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
