import asyncio
import sys
import unittest
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import mcp_server
import server


class MCPAndRouteTests(unittest.TestCase):
    def test_brain_search_and_recent_truncate_content_but_get_note_does_not(self):
        async def run():
            original_search_notes = mcp_server.search_notes
            original_recent_notes = mcp_server.recent_notes
            original_get_note = mcp_server.get_note
            long_content = "x" * (mcp_server.SNIPPET_LENGTH + 25)

            async def fake_search_notes(*args, **kwargs):
                return [{"id": "1", "content": long_content, "note_type": "thought", "source": "manual"}]

            async def fake_recent_notes(*args, **kwargs):
                return [{"id": "2", "content": long_content, "note_type": "thought", "source": "manual"}]

            async def fake_get_note(_note_id):
                return {"id": "3", "content_raw": long_content, "note_type": "thought", "source": "manual"}

            try:
                mcp_server.search_notes = fake_search_notes
                mcp_server.recent_notes = fake_recent_notes
                mcp_server.get_note = fake_get_note

                search_result = await mcp_server.brain_search("query")
                recent_result = await mcp_server.brain_recent()
                note_result = await mcp_server.brain_get_note("3")
            finally:
                mcp_server.search_notes = original_search_notes
                mcp_server.recent_notes = original_recent_notes
                mcp_server.get_note = original_get_note

            self.assertEqual(len(search_result[0]["content"]), mcp_server.SNIPPET_LENGTH + 1)
            self.assertTrue(search_result[0]["content"].endswith("…"))
            self.assertEqual(len(recent_result[0]["content"]), mcp_server.SNIPPET_LENGTH + 1)
            self.assertTrue(recent_result[0]["content"].endswith("…"))
            self.assertEqual(note_result["content_raw"], long_content)

        asyncio.run(run())

    def test_truncate_content_leaves_short_notes_unchanged_and_clamps_length(self):
        results = [{"id": "1", "content": "short note"}]
        truncated = mcp_server._truncate_content(results, length=5)
        self.assertEqual(truncated[0]["content"], "short note")

        long_results = [{"id": "2", "content": "x" * 3000}]
        truncated_long = mcp_server._truncate_content(long_results, length=10_000)
        self.assertEqual(len(truncated_long[0]["content"]), mcp_server.MAX_SNIPPET_LENGTH + 1)
        self.assertTrue(truncated_long[0]["content"].endswith("…"))

    def test_brain_capture_forces_source_to_mcp(self):
        async def run():
            original_capture_note = mcp_server.capture_note
            captured_kwargs = {}

            async def fake_capture_note(**kwargs):
                captured_kwargs.update(kwargs)
                return {"id": "note-1", "status": "created"}

            try:
                mcp_server.capture_note = fake_capture_note
                result = await mcp_server.brain_capture(
                    content="hello from tool",
                    note_type="thought",
                    source="obsidian",
                    tags=["x"],
                    sensitivity="S0",
                )
            finally:
                mcp_server.capture_note = original_capture_note

            self.assertEqual(result["status"], "created")
            self.assertEqual(captured_kwargs["source"], "mcp")
            self.assertEqual(captured_kwargs["metadata"], {"capture_via": "mcp"})

        asyncio.run(run())

    def test_brain_capture_decision_formats_content_and_tags(self):
        async def run():
            original_capture_note = mcp_server.capture_note
            captured_kwargs = {}

            async def fake_capture_note(**kwargs):
                captured_kwargs.update(kwargs)
                return {"id": "decision-1", "status": "created"}

            try:
                mcp_server.capture_note = fake_capture_note
                result = await mcp_server.brain_capture_decision(
                    title="Use retry batch",
                    context="Embeddings can fail.",
                    decision="Run retry after watcher sync.",
                    why="Avoid missing semantic search coverage.",
                    next_step="Monitor backlog counts.",
                    tags=["ops"],
                    sensitivity="S0",
                )
            finally:
                mcp_server.capture_note = original_capture_note

            self.assertEqual(result["status"], "created")
            self.assertEqual(captured_kwargs["note_type"], "decision")
            self.assertEqual(captured_kwargs["source"], "mcp")
            self.assertEqual(captured_kwargs["tags"], ["decision", "ops"])
            self.assertIn("## Context", captured_kwargs["content"])
            self.assertIn("## Decision", captured_kwargs["content"])

        asyncio.run(run())

    def test_brain_capture_conway_memory_uses_atomic_note_contract(self):
        async def run():
            original_capture_note = mcp_server.capture_note
            captured_kwargs = {}

            async def fake_capture_note(**kwargs):
                captured_kwargs.update(kwargs)
                return {"id": "memory-1", "status": "created"}

            try:
                mcp_server.capture_note = fake_capture_note
                result = await mcp_server.brain_capture_conway_memory(
                    content="The user tends to enter early after a sweep move.",
                    category="trading",
                    confidence="high",
                    evidence="Repeated in review.",
                    supersedes=["old-1"],
                    tags=["weekly"],
                )
            finally:
                mcp_server.capture_note = original_capture_note

            self.assertEqual(result["status"], "created")
            self.assertEqual(captured_kwargs["note_type"], "conway_memory")
            self.assertEqual(captured_kwargs["source"], "mcp")
            self.assertIn("category:trading", captured_kwargs["tags"])
            self.assertIn("confidence:high", captured_kwargs["tags"])
            self.assertIn("supersedes:old-1", captured_kwargs["tags"])

        asyncio.run(run())

    def test_brain_update_note_promotion_returns_missing_error(self):
        async def run():
            original_update = mcp_server.update_note_promotion

            async def fake_update(_note_id, status, reason=None):
                return None

            try:
                mcp_server.update_note_promotion = fake_update
                result = await mcp_server.brain_update_note_promotion("missing", "promoted")
            finally:
                mcp_server.update_note_promotion = original_update

            self.assertEqual(result["error"], "Note not found")

        asyncio.run(run())

    def test_brain_compaction_tools_call_core_helpers(self):
        async def run():
            original_backlog = mcp_server.compaction_backlog
            original_compact = mcp_server.compact_notes
            original_defaults = mcp_server.run_default_compaction
            captured = {}

            async def fake_backlog(**kwargs):
                captured["backlog"] = kwargs
                return {"total": 3}

            async def fake_compact(**kwargs):
                captured["compact"] = kwargs
                return {"digest_id": "digest-1"}

            async def fake_defaults():
                return {"selected": 5}

            try:
                mcp_server.compaction_backlog = fake_backlog
                mcp_server.compact_notes = fake_compact
                mcp_server.run_default_compaction = fake_defaults
                backlog = await mcp_server.brain_compaction_backlog(older_than_days=30, source="omi", note_type="memory")
                compacted = await mcp_server.brain_compact_notes("telegram", note_type="thought", limit=10)
                defaults = await mcp_server.brain_run_default_compaction()
            finally:
                mcp_server.compaction_backlog = original_backlog
                mcp_server.compact_notes = original_compact
                mcp_server.run_default_compaction = original_defaults

            self.assertEqual(backlog["total"], 3)
            self.assertEqual(captured["backlog"]["source"], "omi")
            self.assertEqual(compacted["digest_id"], "digest-1")
            self.assertEqual(captured["compact"]["limit"], 10)
            self.assertEqual(defaults["selected"], 5)

        asyncio.run(run())

    def test_brain_task_create_and_prime_call_core_helpers(self):
        async def run():
            original_create = mcp_server.create_task
            original_prime = mcp_server.brain_prime_core
            captured = {}

            async def fake_create_task(**kwargs):
                captured["create"] = kwargs
                return {"id": "task-1", "title": kwargs["title"], "status": "open"}

            async def fake_prime(**kwargs):
                captured["prime"] = kwargs
                return {"markdown": "# Prime"}

            try:
                mcp_server.create_task = fake_create_task
                mcp_server.brain_prime_core = fake_prime
                task = await mcp_server.brain_task_create(
                    title="Build task graph",
                    project="LocalMind",
                    priority=1,
                    tags=["agent-work"],
                )
                prime = await mcp_server.brain_prime(project="LocalMind", limit=3)
            finally:
                mcp_server.create_task = original_create
                mcp_server.brain_prime_core = original_prime

            self.assertEqual(task["id"], "task-1")
            self.assertEqual(captured["create"]["project"], "LocalMind")
            self.assertEqual(captured["create"]["metadata"], {"capture_via": "mcp"})
            self.assertEqual(prime["markdown"], "# Prime")
            self.assertEqual(captured["prime"]["limit"], 3)

        asyncio.run(run())

    def test_brain_task_claim_close_and_links_return_missing_or_payload(self):
        async def run():
            original_claim = mcp_server.claim_task
            original_close = mcp_server.close_task
            original_link_tasks = mcp_server.link_tasks
            original_link_note = mcp_server.link_task_note

            async def fake_claim(_task_id, assignee="agent"):
                return None

            async def fake_close(task_id, completion_note=None):
                return {"id": task_id, "status": "done", "completion_note": completion_note}

            async def fake_link_tasks(from_task_id, to_task_id, link_type="relates_to"):
                return {"from_task_id": from_task_id, "to_task_id": to_task_id, "link_type": link_type}

            async def fake_link_note(task_id, note_id, link_type="relates_to"):
                return {"task_id": task_id, "note_id": note_id, "link_type": link_type}

            try:
                mcp_server.claim_task = fake_claim
                mcp_server.close_task = fake_close
                mcp_server.link_tasks = fake_link_tasks
                mcp_server.link_task_note = fake_link_note
                missing = await mcp_server.brain_task_claim("missing", assignee="codex")
                closed = await mcp_server.brain_task_close("task-1", completion_note="done")
                task_link = await mcp_server.brain_task_link("task-1", "task-2", "blocked_by")
                note_link = await mcp_server.brain_task_link_note("task-1", "note-1", "decision")
            finally:
                mcp_server.claim_task = original_claim
                mcp_server.close_task = original_close
                mcp_server.link_tasks = original_link_tasks
                mcp_server.link_task_note = original_link_note

            self.assertEqual(missing["error"], "Task not found")
            self.assertEqual(closed["status"], "done")
            self.assertEqual(task_link["link_type"], "blocked_by")
            self.assertEqual(note_link["link_type"], "decision")

        asyncio.run(run())

    def test_brain_note_graph_tools_call_core_helpers(self):
        async def run():
            original_link_notes = mcp_server.link_notes
            original_list_note_links = mcp_server.list_note_links
            original_list_target_note_links = mcp_server.list_target_note_links
            captured = {}

            async def fake_link_notes(from_note_id, **kwargs):
                captured["link"] = {"from_note_id": from_note_id, **kwargs}
                return {"from_note_id": from_note_id, "link_type": kwargs["link_type"], "target_type": kwargs["target_type"]}

            async def fake_list_note_links(note_id, **kwargs):
                captured["list"] = {"note_id": note_id, **kwargs}
                return [{"id": "link-1"}]

            async def fake_list_target_note_links(**kwargs):
                captured["target"] = kwargs
                return [{"id": "link-2"}]

            try:
                mcp_server.link_notes = fake_link_notes
                mcp_server.list_note_links = fake_list_note_links
                mcp_server.list_target_note_links = fake_list_target_note_links
                link = await mcp_server.brain_note_link(
                    "note-1",
                    target_type="project",
                    target_ref="LocalMind",
                    link_type="relates_to",
                    reason="project context",
                )
                links = await mcp_server.brain_note_links("note-1", direction="outgoing", limit=3)
                backlinks = await mcp_server.brain_note_backlinks("note-1", link_type="supports")
                target_links = await mcp_server.brain_target_links("project", "LocalMind")
            finally:
                mcp_server.link_notes = original_link_notes
                mcp_server.list_note_links = original_list_note_links
                mcp_server.list_target_note_links = original_list_target_note_links

            self.assertEqual(link["target_type"], "project")
            self.assertEqual(captured["link"]["target_ref"], "LocalMind")
            self.assertEqual(links[0]["id"], "link-1")
            self.assertEqual(captured["list"]["direction"], "incoming")
            self.assertEqual(backlinks[0]["id"], "link-1")
            self.assertEqual(target_links[0]["id"], "link-2")

        asyncio.run(run())

    def test_note_detail_returns_404_for_missing_note(self):
        original_get_note = server.get_note
        original_token = server.SETTINGS.brain_api_token
        try:
            object.__setattr__(server.SETTINGS, "brain_api_token", "test-token")

            async def fake_get_note(_note_id):
                return None

            server.get_note = fake_get_note

            with TestClient(server.app) as client:
                response = client.get(
                    f"/notes/{uuid4()}",
                    headers={"X-API-Token": "test-token"},
                )
        finally:
            server.get_note = original_get_note
            object.__setattr__(server.SETTINGS, "brain_api_token", original_token)

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "Note not found")

    def test_note_detail_returns_note_payload_for_valid_uuid(self):
        original_get_note = server.get_note
        original_token = server.SETTINGS.brain_api_token
        note_id = str(uuid4())
        try:
            object.__setattr__(server.SETTINGS, "brain_api_token", "test-token")

            async def fake_get_note(requested_note_id):
                if requested_note_id != note_id:
                    return None
                return {
                    "id": note_id,
                    "content_raw": "Stored note",
                    "note_type": "thought",
                    "source": "manual",
                }

            server.get_note = fake_get_note

            with TestClient(server.app) as client:
                response = client.get(
                    f"/notes/{note_id}",
                    headers={"X-API-Token": "test-token"},
                )
        finally:
            server.get_note = original_get_note
            object.__setattr__(server.SETTINGS, "brain_api_token", original_token)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["id"], note_id)
        self.assertEqual(response.json()["content_raw"], "Stored note")


if __name__ == "__main__":
    unittest.main()
