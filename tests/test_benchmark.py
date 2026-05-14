import json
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

import run_retrieval_benchmark as benchmark


class RetrievalBenchmarkTests(unittest.TestCase):
    def test_evaluate_case_passes_when_expected_match_is_present(self):
        case = {
            "name": "project final",
            "query": "Project Final",
            "limit": 5,
            "max_rank": 3,
            "expect_any": ["project final 12345"],
            "must_not_include": [],
        }
        results = [
            {
                "id": "1",
                "content": "Project Final 12345",
                "source_ref": "Project Final.md",
                "metadata": {},
                "source": "obsidian",
                "similarity": 1.0,
            }
        ]

        report = benchmark.evaluate_case(case, results)

        self.assertTrue(report["passed"])
        self.assertEqual(report["found_rank"], 1)

    def test_evaluate_case_fails_when_forbidden_hit_is_present(self):
        case = {
            "name": "project note",
            "query": "project",
            "limit": 5,
            "max_rank": 3,
            "expect_any": ["project launch plan"],
            "must_not_include": ["project attachment.pdf"],
        }
        results = [
            {
                "id": "1",
                "content": "project launch plan",
                "source_ref": "Inbox/project.md",
                "metadata": {},
                "source": "obsidian",
                "similarity": 0.9,
            },
            {
                "id": "2",
                "content": "project attachment.pdf",
                "source_ref": "Inbox/project attachment.pdf.md",
                "metadata": {},
                "source": "obsidian",
                "similarity": 0.8,
            },
        ]

        report = benchmark.evaluate_case(case, results)

        self.assertFalse(report["passed"])
        self.assertEqual(report["forbidden_hits"][0]["rank"], 2)

    def test_cases_file_is_valid_json_list(self):
        cases_path = ROOT / "benchmarks" / "retrieval_cases.json"
        cases = json.loads(cases_path.read_text(encoding="utf-8"))

        self.assertIsInstance(cases, list)
        self.assertGreaterEqual(len(cases), 10)
        self.assertIn("name", cases[0])
        self.assertIn("query", cases[0])

    def test_main_writes_json_report(self):
        original_run_cases = benchmark.run_cases

        async def fake_run_cases(_cases):
            return {"total": 1, "passed": 1, "failed": 0, "cases": []}

        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "report.json"
            cases_path = ROOT / "benchmarks" / "retrieval_cases.json"
            argv = sys.argv
            try:
                benchmark.run_cases = fake_run_cases
                sys.argv = [
                    "run_retrieval_benchmark.py",
                    "--cases",
                    str(cases_path),
                    "--json-out",
                    str(out_path),
                ]
                exit_code = benchmark.main()
            finally:
                benchmark.run_cases = original_run_cases
                sys.argv = argv

            self.assertEqual(exit_code, 0)
            self.assertTrue(out_path.exists())


if __name__ == "__main__":
    unittest.main()
