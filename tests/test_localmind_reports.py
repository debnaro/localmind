import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import generate_localmind_reports as reports


class LocalMindReportTests(unittest.TestCase):
    def test_build_health_markdown_includes_core_operational_fields(self):
        content = reports.build_health_markdown(
            generated_at="2026-04-27T10:00:00+00:00",
            health={"status": "ok", "time": "2026-04-27T10:00:00+00:00"},
            backlog={"total": 3, "by_source_status": [{"source": "obsidian", "ingest_status": "embedding_failed", "count": 3}]},
            compaction_backlog={"total": 4, "by_source_type": [{"source": "telegram", "note_type": "thought", "count": 4}]},
            benchmark={"passed": 15, "total": 15, "failed": 0, "cases": []},
            source_quality={"latest_errors": []},
        )

        self.assertIn("# LocalMind Health", content)
        self.assertIn("embedding backlog: `3`", content)
        self.assertIn("compaction backlog: `4`", content)
        self.assertIn("retrieval benchmark: `15/15 passed`", content)

    def test_build_sources_markdown_includes_source_table(self):
        content = reports.build_sources_markdown(
            generated_at="2026-04-27T10:00:00+00:00",
            source_quality={
                "window_days": 7,
                "sources": [
                    {
                        "source": "obsidian",
                        "total": 10,
                        "recent": 2,
                        "missing_embeddings": 1,
                        "missing_embedding_ratio": 0.1,
                        "promoted": 1,
                        "needs_review": 0,
                        "archived": 0,
                        "latest_created_at": "2026-04-27T10:00:00+00:00",
                        "note_types": [{"note_type": "note", "count": 10}],
                    }
                ],
            },
        )

        self.assertIn("# LocalMind Sources", content)
        self.assertIn("| obsidian | 10 | 2 | 1 | 10.00% | 1 | 0 | 0 |", content)
        self.assertIn("`note`: 10", content)

    def test_build_tasks_markdown_groups_work_states(self):
        content = reports.build_tasks_markdown(
            generated_at="2026-04-27T10:00:00+00:00",
            ready_tasks=[{"id": "task-1", "title": "Ship prime", "status": "open", "priority": 1, "project": "LocalMind"}],
            in_progress_tasks=[],
            blocked_tasks=[],
        )

        self.assertIn("# LocalMind Tasks", content)
        self.assertIn("Ship prime", content)
        self.assertIn("## In Progress\n- none", content)

    def test_generate_reports_writes_markdown_files(self):
        original_request_json = reports.request_json
        original_run_http_benchmark = reports.run_http_benchmark

        def fake_request_json(_api_base_url, path, *, api_token, timeout=60):
            if path == "/health":
                return {"status": "ok", "time": "now"}
            if path == "/maintenance/embeddings/backlog":
                return {"total": 0, "by_source_status": []}
            if path.startswith("/maintenance/compaction/backlog"):
                return {"total": 0, "by_source_type": []}
            if path.startswith("/reports/source-quality"):
                return {"window_days": 7, "sources": [], "latest_errors": []}
            if path.startswith("/tasks/ready"):
                return []
            if path.startswith("/tasks?status=in_progress"):
                return []
            if path.startswith("/tasks?status=blocked"):
                return []
            if path.startswith("/prime"):
                return {"markdown": "# LocalMind Prime\n"}
            raise AssertionError(path)

        def fake_benchmark(_api_base_url, _api_token, _cases_path):
            return {"total": 1, "passed": 1, "failed": 0, "cases": []}

        try:
            reports.request_json = fake_request_json
            reports.run_http_benchmark = fake_benchmark
            with tempfile.TemporaryDirectory() as tmpdir:
                result = reports.generate_reports(
                    api_base_url="http://example.com",
                    api_token="token",
                    output_dir=Path(tmpdir),
                )
                self.assertEqual(len(result["written_files"]), 4)
                self.assertTrue((Path(tmpdir) / "LocalMind Health.md").exists())
                self.assertTrue((Path(tmpdir) / "LocalMind Sources.md").exists())
                self.assertTrue((Path(tmpdir) / "LocalMind Tasks.md").exists())
                self.assertTrue((Path(tmpdir) / "LocalMind Prime.md").exists())
        finally:
            reports.request_json = original_request_json
            reports.run_http_benchmark = original_run_http_benchmark


if __name__ == "__main__":
    unittest.main()
