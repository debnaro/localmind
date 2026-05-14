import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import conway_memory_views as views


class ConwayMemoryViewTests(unittest.TestCase):
    def test_clean_analysis_text_strips_briefing_boilerplate(self):
        cleaned = views.clean_analysis_text(
            """
            🌅 Ranný Conway
            **Hlavný focus:** Trading open.
            Podľa toho čo vidím v inboxe si na ceste.
            Skutočný signál: short pri open high len ak je sweep a potvrdenie.
            Odpovedz jedným slovom alebo vetou.
            """
        )

        self.assertIn("Skutočný signál", cleaned)
        self.assertNotIn("Ranný Conway", cleaned)
        self.assertNotIn("Odpovedz", cleaned)

    def test_parse_conway_memory_extracts_structured_tags(self):
        memory = views.parse_conway_memory(
            {
                "id": "a1",
                "content": "The user reacts impulsively to BTC sweep setups.",
                "source": "mcp",
                "note_type": "conway_memory",
                "tags": [
                    "conway",
                    "memory",
                    "category:trading",
                    "confidence:high",
                    "supersedes:old-1",
                ],
                "created_at": "2026-04-10T08:00:00+00:00",
                "updated_at": "2026-04-10T08:00:00+00:00",
            }
        )
        self.assertEqual(memory.category, "trading")
        self.assertEqual(memory.confidence, "high")
        self.assertEqual(memory.supersedes, ["old-1"])
        self.assertFalse(memory.archived)
        self.assertEqual(memory.origin_note_type, "conway_memory")

    def test_parse_conway_memory_infers_category_for_current_briefings(self):
        memory = views.parse_conway_memory(
            {
                "id": "b1",
                "content": "Ranný Conway. Dnes je trading focus, short pri open a BTC setup.",
                "source": "mcp",
                "note_type": "conway_briefing",
                "tags": ["conway", "morning", "briefing"],
                "created_at": "2026-04-10T08:00:00+00:00",
                "updated_at": "2026-04-10T08:00:00+00:00",
            }
        )
        self.assertEqual(memory.category, "trading")
        self.assertEqual(memory.origin_note_type, "conway_briefing")

    def test_find_potential_evolution_pairs_flags_same_theme_memories(self):
        older = views.parse_conway_memory(
            {
                "id": "old",
                "content": "The user reacts impulsively to BTC sweep setups and enters before confirmation.",
                "source": "mcp",
                "note_type": "conway_memory",
                "tags": ["category:trading", "confidence:high"],
                "created_at": "2026-03-01T08:00:00+00:00",
                "updated_at": "2026-03-01T08:00:00+00:00",
            }
        )
        newer = views.parse_conway_memory(
            {
                "id": "new",
                "content": "BTC sweep setups still pull the user into early entries before distribution confirmation.",
                "source": "mcp",
                "note_type": "conway_memory",
                "tags": ["category:trading", "confidence:medium"],
                "created_at": "2026-04-10T08:00:00+00:00",
                "updated_at": "2026-04-10T08:00:00+00:00",
            }
        )

        pairs = views.find_potential_evolution_pairs([older, newer])

        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]["older"].id, "old")
        self.assertEqual(pairs[0]["newer"].id, "new")

    def test_build_views_includes_expected_pages(self):
        memories = [
            views.parse_conway_memory(
                {
                    "id": "x1",
                    "content": "The user has a trading memory. BTC sweeps still pull them into early entries without confirmation.",
                    "source": "mcp",
                    "note_type": "conway_memory",
                    "tags": ["category:trading", "confidence:high"],
                    "created_at": "2026-04-10T08:00:00+00:00",
                    "updated_at": "2026-04-10T08:00:00+00:00",
                }
            ),
            views.parse_conway_memory(
                {
                    "id": "x2",
                    "content": "Productivity memory",
                    "source": "mcp",
                    "note_type": "conway_memory",
                    "tags": ["category:productivity", "confidence:medium"],
                    "created_at": "2026-04-11T08:00:00+00:00",
                    "updated_at": "2026-04-11T08:00:00+00:00",
                }
            ),
        ]

        pages = views.build_conway_memory_views(memories)

        self.assertIn("_Index.md", pages)
        self.assertIn("Trading.md", pages)
        self.assertIn("Contradiction Audit.md", pages)
        self.assertIn("Stale Review.md", pages)
        self.assertIn("category:trading", pages["Trading.md"])
        self.assertIn("## Current Summary", pages["Trading.md"])
        self.assertIn("## Recurring Patterns", pages["Trading.md"])
        self.assertIn("## Watchouts", pages["Trading.md"])
        self.assertIn("## What Changed Recently", pages["Trading.md"])

    def test_build_views_can_use_ai_synthesis_block(self):
        memories = [
            views.parse_conway_memory(
                {
                    "id": "x1",
                    "content": "The user has a trading memory. BTC sweeps still pull them into early entries without confirmation.",
                    "source": "mcp",
                    "note_type": "conway_memory",
                    "tags": ["category:trading", "confidence:high"],
                    "created_at": "2026-04-10T08:00:00+00:00",
                    "updated_at": "2026-04-10T08:00:00+00:00",
                }
            )
        ]
        original_generate = views.generate_category_ai_synthesis

        def fake_generate(category, memories, *, config):
            return {
                "current_summary": ["AI summary line"],
                "recurring_patterns": ["AI pattern line"],
                "watchouts": ["AI watchout line"],
                "what_changed_recently": ["AI recent line"],
            }

        try:
            views.generate_category_ai_synthesis = fake_generate
            pages = views.build_conway_memory_views(
                memories,
                synthesis_config=views.ConwaySynthesisConfig(enabled=True, ollama_url="http://example.com", model="fake"),
            )
        finally:
            views.generate_category_ai_synthesis = original_generate

        self.assertIn("AI-generated synthesis over top signal notes.", pages["Trading.md"])
        self.assertIn("AI summary line", pages["Trading.md"])
        self.assertIn("AI pattern line", pages["Trading.md"])

    def test_write_views_creates_markdown_files(self):
        pages = {
            "_Index.md": "# Index\n",
            "Trading.md": "# Trading\n",
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            written = views.write_conway_memory_views(Path(tmpdir), pages)
            self.assertEqual(len(written), 2)
            self.assertTrue((Path(tmpdir) / "_Index.md").exists())
            self.assertTrue((Path(tmpdir) / "Trading.md").exists())

    def test_generate_conway_memory_views_uses_api_payload_and_writes_files(self):
        sample_rows = [
            {
                "id": "x1",
                "content": "The user postpones Monday trading tasks.",
                "source": "mcp",
                "note_type": "conway_memory",
                "tags": ["category:trading", "confidence:high"],
                "created_at": "2026-04-01T08:00:00+00:00",
                "updated_at": "2026-04-01T08:00:00+00:00",
            }
        ]

        original_fetch = views.fetch_conway_memories

        def fake_fetch(**kwargs):
            return [views.parse_conway_memory(row) for row in sample_rows]

        try:
            views.fetch_conway_memories = fake_fetch
            with tempfile.TemporaryDirectory() as tmpdir:
                report = views.generate_conway_memory_views(
                    api_base_url="http://example.com",
                    api_token="token",
                    output_dir=Path(tmpdir),
                    dry_run=False,
                    enable_ai_synthesis=False,
                )
                self.assertEqual(report["memories"], 1)
                self.assertTrue((Path(tmpdir) / "_Index.md").exists())
        finally:
            views.fetch_conway_memories = original_fetch

    def test_fetch_conway_memories_filters_current_conway_note_types(self):
        payload = [
            {
                "id": "briefing-1",
                "content": "Trading focus today",
                "source": "mcp",
                "note_type": "conway_briefing",
                "tags": ["conway", "briefing"],
                "created_at": "2026-04-10T08:00:00+00:00",
                "updated_at": "2026-04-10T08:00:00+00:00",
            },
            {
                "id": "other-1",
                "content": "Plain MCP note",
                "source": "mcp",
                "note_type": "thought",
                "tags": ["misc"],
                "created_at": "2026-04-10T08:00:00+00:00",
                "updated_at": "2026-04-10T08:00:00+00:00",
            },
        ]

        original_urlopen = views.request.urlopen

        class _Response:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def read(self):
                import json

                return json.dumps(payload).encode("utf-8")

        def fake_urlopen(req, timeout=60):
            return _Response()

        try:
            views.request.urlopen = fake_urlopen
            memories = views.fetch_conway_memories(
                api_base_url="http://example.com",
                api_token="token",
                limit=10,
            )
        finally:
            views.request.urlopen = original_urlopen

        self.assertEqual(len(memories), 1)
        self.assertEqual(memories[0].id, "briefing-1")

    def test_recent_change_lines_surface_emerging_themes(self):
        recent = views.parse_conway_memory(
            {
                "id": "recent-1",
                "content": "The user is building a new workflow for journaling and checkpoint review cadence.",
                "source": "mcp",
                "note_type": "conway_reply",
                "tags": ["conway", "category:productivity"],
                "created_at": "2026-04-21T08:00:00+00:00",
                "updated_at": "2026-04-21T08:00:00+00:00",
            }
        )
        older = views.parse_conway_memory(
            {
                "id": "old-1",
                "content": "The user is working on focus and task execution.",
                "source": "mcp",
                "note_type": "conway_reply",
                "tags": ["conway", "category:productivity"],
                "created_at": "2026-03-01T08:00:00+00:00",
                "updated_at": "2026-03-01T08:00:00+00:00",
            }
        )

        lines = views.build_recent_change_lines("productivity", [recent, older], recent_days=30)

        self.assertTrue(any("emerging themes" in line for line in lines))

    def test_watchout_lines_pick_risk_language(self):
        memory = views.parse_conway_memory(
            {
                "id": "risk-1",
                "content": "The user makes early entries on BTC sweeps and then feels FOMO while chasing the move.",
                "source": "mcp",
                "note_type": "conway_briefing",
                "tags": ["conway", "category:trading"],
                "created_at": "2026-04-10T08:00:00+00:00",
                "updated_at": "2026-04-10T08:00:00+00:00",
            }
        )

        lines = views.build_watchout_lines("trading", [memory])

        self.assertTrue(any("early entry" in line.lower() or "fomo" in line.lower() for line in lines))

    def test_recent_change_lines_use_cleaned_signal_snippet(self):
        recent = views.parse_conway_memory(
            {
                "id": "recent-clean",
                "content": """
                🌅 Ranný Conway
                Podľa toho čo vidím v inboxe si na ceste.
                Skutočný signál: priprav short pri open high len po sweep potvrdení.
                Odpovedz jedným slovom alebo vetou.
                """,
                "source": "mcp",
                "note_type": "conway_briefing",
                "tags": ["conway", "category:trading"],
                "created_at": "2026-04-21T08:00:00+00:00",
                "updated_at": "2026-04-21T08:00:00+00:00",
            }
        )

        lines = views.build_recent_change_lines("trading", [recent], recent_days=30)

        self.assertTrue(any("Skutočný signál" in line for line in lines))

    def test_relevant_sentences_for_category_prefers_category_signal(self):
        memory = views.parse_conway_memory(
            {
                "id": "mixed-1",
                "content": """
                Večerná reflexia.
                Mini Cooper je stále otvorený.
                Ranný beh druhý deň za sebou bez neho.
                Smoothie bolo ráno hotové.
                """,
                "source": "mcp",
                "note_type": "conway_briefing",
                "tags": ["conway", "category:health"],
                "created_at": "2026-04-19T08:00:00+00:00",
                "updated_at": "2026-04-19T08:00:00+00:00",
            }
        )

        lines = views.relevant_sentences_for_category(memory, "health", limit=2)

        self.assertTrue(any("Ranný beh" in line or "Smoothie" in line for line in lines))


if __name__ == "__main__":
    unittest.main()
