import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import close_db_pool, init_db_pool, search_notes


def row_haystack(row: dict[str, Any]) -> str:
    pieces = [
        str(row.get("content", "")),
        str(row.get("source_ref", "")),
        str(row.get("note_type", "")),
        json.dumps(row.get("metadata", {}), ensure_ascii=False),
    ]
    return "\n".join(pieces).lower()


def evaluate_case(case: dict[str, Any], results: list[dict[str, Any]]) -> dict[str, Any]:
    max_rank = int(case.get("max_rank", case.get("limit", 5)))
    expect_any = [item.lower() for item in case.get("expect_any", [])]
    must_not_include = [item.lower() for item in case.get("must_not_include", [])]

    found_rank = None
    found_match = None
    forbidden_hits: list[dict[str, Any]] = []

    for index, row in enumerate(results[:max_rank], start=1):
        haystack = row_haystack(row)
        if found_rank is None:
            for expected in expect_any:
                if expected in haystack:
                    found_rank = index
                    found_match = expected
                    break
        for forbidden in must_not_include:
            if forbidden in haystack:
                forbidden_hits.append(
                    {
                        "rank": index,
                        "substring": forbidden,
                        "id": row.get("id"),
                        "source_ref": row.get("source_ref"),
                    }
                )

    passed = found_rank is not None and not forbidden_hits
    return {
        "name": case["name"],
        "query": case["query"],
        "passed": passed,
        "found_rank": found_rank,
        "found_match": found_match,
        "forbidden_hits": forbidden_hits,
        "top_results": [
            {
                "rank": index,
                "id": row.get("id"),
                "source": row.get("source"),
                "source_ref": row.get("source_ref"),
                "similarity": row.get("similarity"),
                "content_preview": row.get("content", "")[:120],
            }
            for index, row in enumerate(results[:max_rank], start=1)
        ],
    }


async def run_cases(cases: list[dict[str, Any]]) -> dict[str, Any]:
    await init_db_pool()
    try:
        results = []
        for case in cases:
            rows = await search_notes(
                case["query"],
                limit=int(case.get("limit", 5)),
                note_type=case.get("note_type"),
                source=case.get("source"),
            )
            results.append(evaluate_case(case, rows))
    finally:
        await close_db_pool()

    passed = sum(1 for item in results if item["passed"])
    failed = len(results) - passed
    return {
        "total": len(results),
        "passed": passed,
        "failed": failed,
        "cases": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run LocalMind retrieval benchmark cases.")
    parser.add_argument(
        "--cases",
        default=str(ROOT / "benchmarks" / "retrieval_cases.json"),
        help="Path to retrieval benchmark JSON cases.",
    )
    parser.add_argument("--json-out", help="Optional path to write the benchmark report as JSON.")
    args = parser.parse_args()

    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    report = asyncio.run(run_cases(cases))

    print(f"Retrieval benchmark: {report['passed']}/{report['total']} passed")
    for item in report["cases"]:
        status = "PASS" if item["passed"] else "FAIL"
        print(f"[{status}] {item['name']} :: {item['query']}")
        if item["found_rank"] is not None:
            print(f"  match at rank {item['found_rank']} via '{item['found_match']}'")
        else:
            print("  expected match not found in allowed rank window")
        if item["forbidden_hits"]:
            print("  forbidden hits:")
            for hit in item["forbidden_hits"]:
                print(f"    rank {hit['rank']}: {hit['substring']} ({hit['source_ref']})")
        if not item["passed"]:
            for row in item["top_results"]:
                print(
                    f"  top[{row['rank']}] {row['source']} {row['similarity']} "
                    f"{row['source_ref']} :: {row['content_preview']}"
                )

    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    return 0 if report["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
