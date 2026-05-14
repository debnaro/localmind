import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import omi_import


MEMORIES_SCHEMA = """
CREATE TABLE memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    backendId TEXT,
    deleted BOOLEAN NOT NULL DEFAULT 0,
    content TEXT NOT NULL,
    category TEXT NOT NULL,
    tagsJson TEXT,
    visibility TEXT,
    reviewed BOOLEAN NOT NULL DEFAULT 0,
    userReview BOOLEAN,
    manuallyAdded BOOLEAN NOT NULL DEFAULT 0,
    scoring TEXT,
    source TEXT,
    conversationId TEXT,
    confidence DOUBLE,
    reasoning TEXT,
    sourceApp TEXT,
    contextSummary TEXT,
    currentActivity TEXT,
    createdAt DATETIME NOT NULL,
    updatedAt DATETIME NOT NULL,
    windowTitle TEXT,
    headline TEXT
)
"""


class OmiImportTests(unittest.TestCase):
    def test_is_high_value_omi_memory_accepts_manual_and_interesting(self):
        self.assertTrue(
            omi_import.is_high_value_omi_memory(
                {"category": "manual", "content": "Useful manual memory", "confidence": 0.1, "reviewed": 0, "manuallyAdded": 0}
            )
        )
        self.assertTrue(
            omi_import.is_high_value_omi_memory(
                {"category": "interesting", "content": "Useful idea", "confidence": 0.95, "reviewed": 0, "manuallyAdded": 0}
            )
        )

    def test_is_high_value_omi_memory_rejects_system_noise_unless_reviewed(self):
        self.assertFalse(
            omi_import.is_high_value_omi_memory(
                {"category": "system", "content": "Focused on Telegram", "confidence": 0.95, "reviewed": 0, "manuallyAdded": 0}
            )
        )
        self.assertTrue(
            omi_import.is_high_value_omi_memory(
                {"category": "system", "content": "Reviewed system memory", "confidence": 0.2, "reviewed": 1, "manuallyAdded": 0}
            )
        )

    def test_is_high_value_omi_memory_rejects_email_derived_manual_noise(self):
        self.assertFalse(
            omi_import.is_high_value_omi_memory(
                {"category": "manual", "content": 'Email from Perplexity — "Comet for Android is here"', "confidence": 1.0, "reviewed": 1, "manuallyAdded": 1}
            )
        )

    def test_build_omi_capture_payload_formats_source_and_metadata(self):
        payload = omi_import.build_omi_capture_payload(
            {
                "id": 42,
                "backendId": "abc",
                "content": "POC shifting higher is typically bearish.",
                "category": "interesting",
                "tagsJson": json.dumps(["trading", "discord"]),
                "visibility": "private",
                "reviewed": 0,
                "userReview": None,
                "manuallyAdded": 0,
                "scoring": None,
                "source": "desktop",
                "conversationId": "conv-1",
                "confidence": 0.9,
                "reasoning": "High signal.",
                "sourceApp": "Discord",
                "contextSummary": "Trading discussion",
                "currentActivity": "Reading charts",
                "createdAt": "2026-04-17 10:00:00.000",
                "updatedAt": "2026-04-17 10:05:00.000",
                "windowTitle": "Discord",
                "headline": "Jelle (Discord)",
            }
        )

        self.assertEqual(payload["source"], "omi")
        self.assertEqual(payload["source_ref"], "omi-memory:abc")
        self.assertEqual(payload["note_type"], "memory")
        self.assertIn("omi", payload["tags"])
        self.assertIn("interesting", payload["tags"])
        self.assertIn("discord", payload["tags"])
        self.assertIn("# Jelle (Discord)", payload["content"])
        self.assertEqual(payload["metadata"]["omi"]["source_app"], "Discord")

    def test_load_omi_memories_reads_sqlite_rows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "omi.db"
            conn = sqlite3.connect(db_path)
            try:
                conn.execute(MEMORIES_SCHEMA)
                conn.execute(
                    """
                    INSERT INTO memories (
                        backendId, deleted, content, category, tagsJson, visibility, reviewed,
                        userReview, manuallyAdded, scoring, source, conversationId, confidence,
                        reasoning, sourceApp, contextSummary, currentActivity, createdAt, updatedAt,
                        windowTitle, headline
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "backend-1",
                        0,
                        "User is developing LocalMind.",
                        "manual",
                        json.dumps(["dev"]),
                        "private",
                        1,
                        None,
                        1,
                        None,
                        "desktop",
                        "conv-1",
                        1.0,
                        "Strong signal",
                        "Codex",
                        "Coding session",
                        "Editing code",
                        "2026-04-17 09:00:00.000",
                        "2026-04-17 09:01:00.000",
                        "Codex",
                        "LocalMind coding",
                    ),
                )
                conn.commit()
            finally:
                conn.close()

            rows = omi_import.load_omi_memories(db_path)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["backendId"], "backend-1")
        self.assertEqual(rows[0]["category"], "manual")

    def test_compact_sync_report_removes_noisy_details(self):
        report = {
            "considered": 10,
            "selected": 5,
            "created": 1,
            "results": [{"id": 1, "status": "unchanged"}],
            "skipped_ids": [2, 3, 4],
        }

        compact = omi_import.compact_sync_report(report)

        self.assertEqual(compact["considered"], 10)
        self.assertEqual(compact["created"], 1)
        self.assertNotIn("results", compact)
        self.assertNotIn("skipped_ids", compact)


if __name__ == "__main__":
    unittest.main()
