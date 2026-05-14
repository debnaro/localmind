import asyncio
import sys
import unittest
from pathlib import Path

from fastapi import HTTPException
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import server


class ServerAuthTests(unittest.TestCase):
    def test_require_token_fails_closed_when_missing_server_token(self):
        async def run():
            original_token = server.SETTINGS.brain_api_token
            try:
                object.__setattr__(server.SETTINGS, "brain_api_token", "")
                with self.assertRaises(HTTPException) as ctx:
                    await server.require_token(x_api_token="anything")
            finally:
                object.__setattr__(server.SETTINGS, "brain_api_token", original_token)

            self.assertEqual(ctx.exception.status_code, 500)

        asyncio.run(run())

    def test_embedding_backlog_endpoint_returns_payload(self):
        original_token = server.SETTINGS.brain_api_token
        original_backlog = server.embedding_backlog
        try:
            object.__setattr__(server.SETTINGS, "brain_api_token", "test-token")

            async def fake_backlog(source=None):
                return {"total": 2, "by_source_status": [{"source": source or "obsidian", "ingest_status": "embedding_failed", "count": 2}]}

            server.embedding_backlog = fake_backlog
            with TestClient(server.app) as client:
                response = client.get(
                    "/maintenance/embeddings/backlog?source=obsidian",
                    headers={"X-API-Token": "test-token"},
                )
        finally:
            object.__setattr__(server.SETTINGS, "brain_api_token", original_token)
            server.embedding_backlog = original_backlog

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total"], 2)

    def test_embedding_retry_endpoint_returns_payload(self):
        original_token = server.SETTINGS.brain_api_token
        original_retry = server.retry_missing_embeddings
        try:
            object.__setattr__(server.SETTINGS, "brain_api_token", "test-token")

            async def fake_retry(limit=25, source=None):
                return {"selected": limit, "succeeded": 1, "failed": 0, "source": source}

            server.retry_missing_embeddings = fake_retry
            with TestClient(server.app) as client:
                response = client.post(
                    "/maintenance/embeddings/retry?limit=10&source=obsidian",
                    headers={"X-API-Token": "test-token"},
                )
        finally:
            object.__setattr__(server.SETTINGS, "brain_api_token", original_token)
            server.retry_missing_embeddings = original_retry

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["selected"], 10)

    def test_require_token_rejects_invalid_client_token(self):
        async def run():
            original_token = server.SETTINGS.brain_api_token
            try:
                object.__setattr__(server.SETTINGS, "brain_api_token", "expected-token")
                with self.assertRaises(HTTPException) as ctx:
                    await server.require_token(x_api_token="wrong-token")
            finally:
                object.__setattr__(server.SETTINGS, "brain_api_token", original_token)

            self.assertEqual(ctx.exception.status_code, 401)

        asyncio.run(run())

    def test_api_status_alias_returns_health_payload(self):
        with TestClient(server.app) as client:
            response = client.get("/api/status")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")
        self.assertIn("time", response.json())

    def test_recent_endpoint_passes_note_type_and_tag_filters(self):
        original_token = server.SETTINGS.brain_api_token
        original_recent = server.recent_notes
        captured = {}
        try:
            object.__setattr__(server.SETTINGS, "brain_api_token", "test-token")

            async def fake_recent(limit=20, source=None, note_type=None, tag=None):
                captured.update(
                    {
                        "limit": limit,
                        "source": source,
                        "note_type": note_type,
                        "tag": tag,
                    }
                )
                return [{"id": "1"}]

            server.recent_notes = fake_recent
            with TestClient(server.app) as client:
                response = client.get(
                    "/recent?limit=12&source=mcp&note_type=conway_memory&tag=category:trading",
                    headers={"X-API-Token": "test-token"},
                )
        finally:
            object.__setattr__(server.SETTINGS, "brain_api_token", original_token)
            server.recent_notes = original_recent

        self.assertEqual(response.status_code, 200)
        self.assertEqual(captured["limit"], 12)
        self.assertEqual(captured["source"], "mcp")
        self.assertEqual(captured["note_type"], "conway_memory")
        self.assertEqual(captured["tag"], "category:trading")

    def test_search_endpoint_passes_tag_filter(self):
        original_token = server.SETTINGS.brain_api_token
        original_search = server.search_notes
        captured = {}
        try:
            object.__setattr__(server.SETTINGS, "brain_api_token", "test-token")

            async def fake_search(query, limit=5, note_type=None, source=None, tag=None):
                captured.update(
                    {
                        "query": query,
                        "limit": limit,
                        "note_type": note_type,
                        "source": source,
                        "tag": tag,
                    }
                )
                return [{"id": "1"}]

            server.search_notes = fake_search
            with TestClient(server.app) as client:
                response = client.get(
                    "/search?q=BTC+sweep+setup&limit=3&note_type=conway_memory&source=mcp&tag=category:trading",
                    headers={"X-API-Token": "test-token"},
                )
        finally:
            object.__setattr__(server.SETTINGS, "brain_api_token", original_token)
            server.search_notes = original_search

        self.assertEqual(response.status_code, 200)
        self.assertEqual(captured["query"], "BTC sweep setup")
        self.assertEqual(captured["limit"], 3)
        self.assertEqual(captured["note_type"], "conway_memory")
        self.assertEqual(captured["source"], "mcp")
        self.assertEqual(captured["tag"], "category:trading")

    def test_patch_note_tags_endpoint_returns_updated_note(self):
        original_token = server.SETTINGS.brain_api_token
        original_update = server.update_note_tags
        try:
            object.__setattr__(server.SETTINGS, "brain_api_token", "test-token")

            async def fake_update(note_id, add_tags=None, remove_tags=None):
                self.assertEqual(add_tags, ["archived"])
                self.assertEqual(remove_tags, ["weekly_observations"])
                return {
                    "id": note_id,
                    "tags": ["conway", "memory", "archived"],
                }

            server.update_note_tags = fake_update
            with TestClient(server.app) as client:
                response = client.patch(
                    "/notes/0f6acfa0-cf7d-4d05-8c2e-8151ddf6f68d",
                    headers={"X-API-Token": "test-token"},
                    json={
                        "add_tags": ["archived"],
                        "remove_tags": ["weekly_observations"],
                    },
                )
        finally:
            object.__setattr__(server.SETTINGS, "brain_api_token", original_token)
            server.update_note_tags = original_update

        self.assertEqual(response.status_code, 200)
        self.assertIn("archived", response.json()["tags"])

    def test_patch_note_tags_returns_404_for_missing_note(self):
        original_token = server.SETTINGS.brain_api_token
        original_update = server.update_note_tags
        try:
            object.__setattr__(server.SETTINGS, "brain_api_token", "test-token")

            async def fake_update(_note_id, add_tags=None, remove_tags=None):
                return None

            server.update_note_tags = fake_update
            with TestClient(server.app) as client:
                response = client.patch(
                    "/notes/0f6acfa0-cf7d-4d05-8c2e-8151ddf6f68d",
                    headers={"X-API-Token": "test-token"},
                    json={"add_tags": ["archived"]},
                )
        finally:
            object.__setattr__(server.SETTINGS, "brain_api_token", original_token)
            server.update_note_tags = original_update

        self.assertEqual(response.status_code, 404)

    def test_note_promotion_endpoint_returns_updated_note(self):
        original_token = server.SETTINGS.brain_api_token
        original_update = server.update_note_promotion
        try:
            object.__setattr__(server.SETTINGS, "brain_api_token", "test-token")

            async def fake_update(note_id, status, reason=None):
                self.assertEqual(status, "promoted")
                self.assertEqual(reason, "important")
                return {"id": note_id, "tags": ["promoted", "high_signal"]}

            server.update_note_promotion = fake_update
            with TestClient(server.app) as client:
                response = client.post(
                    "/notes/0f6acfa0-cf7d-4d05-8c2e-8151ddf6f68d/promotion",
                    headers={"X-API-Token": "test-token"},
                    json={"status": "promoted", "reason": "important"},
                )
        finally:
            object.__setattr__(server.SETTINGS, "brain_api_token", original_token)
            server.update_note_promotion = original_update

        self.assertEqual(response.status_code, 200)
        self.assertIn("promoted", response.json()["tags"])

    def test_note_link_endpoints_call_helpers(self):
        original_token = server.SETTINGS.brain_api_token
        original_link_notes = server.link_notes
        original_list_note_links = server.list_note_links
        original_list_target_note_links = server.list_target_note_links
        captured = {}
        try:
            object.__setattr__(server.SETTINGS, "brain_api_token", "test-token")

            async def fake_link_notes(from_note_id, **kwargs):
                captured["link"] = {"from_note_id": from_note_id, **kwargs}
                return {"from_note_id": from_note_id, "link_type": kwargs["link_type"], "target_type": kwargs["target_type"]}

            async def fake_list_note_links(note_id, **kwargs):
                captured["list"] = {"note_id": note_id, **kwargs}
                return [{"id": "link-1", "direction": kwargs["direction"]}]

            async def fake_list_target_note_links(**kwargs):
                captured["target"] = kwargs
                return [{"id": "link-2", "target_ref": kwargs["target_ref"]}]

            server.link_notes = fake_link_notes
            server.list_note_links = fake_list_note_links
            server.list_target_note_links = fake_list_target_note_links
            with TestClient(server.app) as client:
                note_id = "0f6acfa0-cf7d-4d05-8c2e-8151ddf6f68d"
                create_response = client.post(
                    f"/notes/{note_id}/links",
                    headers={"X-API-Token": "test-token"},
                    json={
                        "target_type": "project",
                        "target_ref": "LocalMind",
                        "link_type": "relates_to",
                        "strength": 0.75,
                        "reason": "project context",
                    },
                )
                list_response = client.get(
                    f"/notes/{note_id}/links?direction=outgoing&limit=3",
                    headers={"X-API-Token": "test-token"},
                )
                backlinks_response = client.get(
                    f"/notes/{note_id}/backlinks?link_type=supports",
                    headers={"X-API-Token": "test-token"},
                )
                target_response = client.get(
                    "/links/target?target_type=project&target_ref=Open%20Brain",
                    headers={"X-API-Token": "test-token"},
                )
        finally:
            object.__setattr__(server.SETTINGS, "brain_api_token", original_token)
            server.link_notes = original_link_notes
            server.list_note_links = original_list_note_links
            server.list_target_note_links = original_list_target_note_links

        self.assertEqual(create_response.status_code, 200)
        self.assertEqual(captured["link"]["target_ref"], "LocalMind")
        self.assertEqual(list_response.json()[0]["direction"], "outgoing")
        self.assertEqual(backlinks_response.json()[0]["direction"], "incoming")
        self.assertEqual(target_response.json()[0]["target_ref"], "LocalMind")

    def test_source_quality_endpoint_returns_payload(self):
        original_token = server.SETTINGS.brain_api_token
        original_report = server.source_quality_report
        try:
            object.__setattr__(server.SETTINGS, "brain_api_token", "test-token")

            async def fake_report(days=7):
                return {"window_days": days, "sources": [{"source": "obsidian", "total": 10}], "latest_errors": []}

            server.source_quality_report = fake_report
            with TestClient(server.app) as client:
                response = client.get(
                    "/reports/source-quality?days=14",
                    headers={"X-API-Token": "test-token"},
                )
        finally:
            object.__setattr__(server.SETTINGS, "brain_api_token", original_token)
            server.source_quality_report = original_report

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["window_days"], 14)

    def test_compaction_maintenance_endpoints(self):
        original_token = server.SETTINGS.brain_api_token
        original_backlog = server.compaction_backlog
        original_compact = server.compact_notes
        original_defaults = server.run_default_compaction
        captured = {}
        try:
            object.__setattr__(server.SETTINGS, "brain_api_token", "test-token")

            async def fake_backlog(**kwargs):
                captured["backlog"] = kwargs
                return {"total": 4}

            async def fake_compact(**kwargs):
                captured["compact"] = kwargs
                return {"digest_id": "digest-1"}

            async def fake_defaults():
                return {"selected": 5}

            server.compaction_backlog = fake_backlog
            server.compact_notes = fake_compact
            server.run_default_compaction = fake_defaults
            with TestClient(server.app) as client:
                backlog_response = client.get(
                    "/maintenance/compaction/backlog?older_than_days=30&source=omi&note_type=memory",
                    headers={"X-API-Token": "test-token"},
                )
                compact_response = client.post(
                    "/maintenance/compaction/run?source=telegram&note_type=thought&limit=10",
                    headers={"X-API-Token": "test-token"},
                )
                default_response = client.post(
                    "/maintenance/compaction/run",
                    headers={"X-API-Token": "test-token"},
                )
        finally:
            object.__setattr__(server.SETTINGS, "brain_api_token", original_token)
            server.compaction_backlog = original_backlog
            server.compact_notes = original_compact
            server.run_default_compaction = original_defaults

        self.assertEqual(backlog_response.json()["total"], 4)
        self.assertEqual(captured["backlog"]["source"], "omi")
        self.assertEqual(compact_response.json()["digest_id"], "digest-1")
        self.assertEqual(captured["compact"]["limit"], 10)
        self.assertEqual(default_response.json()["selected"], 5)

    def test_task_create_and_ready_endpoints(self):
        original_token = server.SETTINGS.brain_api_token
        original_create = server.create_task
        original_ready = server.ready_tasks
        captured = {}
        try:
            object.__setattr__(server.SETTINGS, "brain_api_token", "test-token")

            async def fake_create(**kwargs):
                captured["create"] = kwargs
                return {"id": "task-1", "title": kwargs["title"], "status": kwargs["status"]}

            async def fake_ready(project=None, limit=20):
                captured["ready"] = {"project": project, "limit": limit}
                return [{"id": "task-1", "title": "Build prime", "status": "open"}]

            server.create_task = fake_create
            server.ready_tasks = fake_ready
            with TestClient(server.app) as client:
                create_response = client.post(
                    "/tasks",
                    headers={"X-API-Token": "test-token"},
                    json={"title": "Build prime", "project": "LocalMind", "priority": 1},
                )
                ready_response = client.get(
                    "/tasks/ready?project=Open%20Brain&limit=3",
                    headers={"X-API-Token": "test-token"},
                )
        finally:
            object.__setattr__(server.SETTINGS, "brain_api_token", original_token)
            server.create_task = original_create
            server.ready_tasks = original_ready

        self.assertEqual(create_response.status_code, 200)
        self.assertEqual(captured["create"]["project"], "LocalMind")
        self.assertEqual(ready_response.status_code, 200)
        self.assertEqual(captured["ready"]["limit"], 3)

    def test_task_claim_close_links_and_prime_endpoints(self):
        original_token = server.SETTINGS.brain_api_token
        original_claim = server.claim_task
        original_close = server.close_task
        original_link_tasks = server.link_tasks
        original_link_note = server.link_task_note
        original_prime = server.brain_prime
        try:
            object.__setattr__(server.SETTINGS, "brain_api_token", "test-token")

            async def fake_claim(task_id, assignee="agent"):
                return {"id": task_id, "status": "in_progress", "assignee": assignee}

            async def fake_close(task_id, completion_note=None):
                return {"id": task_id, "status": "done", "completion_note": completion_note}

            async def fake_link_tasks(from_task_id, to_task_id, link_type="relates_to"):
                return {"from_task_id": from_task_id, "to_task_id": to_task_id, "link_type": link_type}

            async def fake_link_note(task_id, note_id, link_type="relates_to"):
                return {"task_id": task_id, "note_id": note_id, "link_type": link_type}

            async def fake_prime(project=None, query=None, limit=5):
                return {"project": project, "query": query, "limit": limit, "markdown": "# Prime"}

            server.claim_task = fake_claim
            server.close_task = fake_close
            server.link_tasks = fake_link_tasks
            server.link_task_note = fake_link_note
            server.brain_prime = fake_prime
            with TestClient(server.app) as client:
                task_id = "0f6acfa0-cf7d-4d05-8c2e-8151ddf6f68d"
                note_id = "11111111-1111-4111-8111-111111111111"
                claim_response = client.post(
                    f"/tasks/{task_id}/claim",
                    headers={"X-API-Token": "test-token"},
                    json={"assignee": "codex"},
                )
                close_response = client.post(
                    f"/tasks/{task_id}/close",
                    headers={"X-API-Token": "test-token"},
                    json={"completion_note": "done"},
                )
                task_link_response = client.post(
                    f"/tasks/{task_id}/links",
                    headers={"X-API-Token": "test-token"},
                    json={"to_task_id": "22222222-2222-4222-8222-222222222222", "link_type": "blocked_by"},
                )
                note_link_response = client.post(
                    f"/tasks/{task_id}/notes",
                    headers={"X-API-Token": "test-token"},
                    json={"note_id": note_id, "link_type": "decision"},
                )
                prime_response = client.get(
                    "/prime?project=Open%20Brain&limit=2",
                    headers={"X-API-Token": "test-token"},
                )
        finally:
            object.__setattr__(server.SETTINGS, "brain_api_token", original_token)
            server.claim_task = original_claim
            server.close_task = original_close
            server.link_tasks = original_link_tasks
            server.link_task_note = original_link_note
            server.brain_prime = original_prime

        self.assertEqual(claim_response.json()["assignee"], "codex")
        self.assertEqual(close_response.json()["status"], "done")
        self.assertEqual(task_link_response.json()["link_type"], "blocked_by")
        self.assertEqual(note_link_response.json()["link_type"], "decision")
        self.assertEqual(prime_response.json()["limit"], 2)


if __name__ == "__main__":
    unittest.main()
