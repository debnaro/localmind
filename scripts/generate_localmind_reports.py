from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib import error, parse, request

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


DEFAULT_API_BASE_URL = "http://127.0.0.1:8765"
DEFAULT_OUTPUT_DIR = Path.home() / "LocalMindGenerated"
DEFAULT_CASES_PATH = ROOT / "benchmarks" / "retrieval_cases.json"


def request_json(api_base_url: str, path: str, *, api_token: str, timeout: int = 60) -> Any:
    req = request.Request(
        f"{api_base_url.rstrip('/')}{path}",
        headers={"X-API-Token": api_token, "X-Client-Name": "localmind-report-generator"},
        method="GET",
    )
    try:
        with request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"LocalMind API request failed: {exc.code} {detail}") from exc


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


def run_http_benchmark(api_base_url: str, api_token: str, cases_path: Path) -> dict[str, Any]:
    cases = json.loads(cases_path.read_text(encoding="utf-8"))
    results = []
    for case in cases:
        query = parse.urlencode(
            {
                "q": case["query"],
                "limit": int(case.get("limit", 5)),
                **({"source": case["source"]} if case.get("source") else {}),
                **({"note_type": case["note_type"]} if case.get("note_type") else {}),
                **({"tag": case["tag"]} if case.get("tag") else {}),
            }
        )
        rows = request_json(api_base_url, f"/search?{query}", api_token=api_token, timeout=90)
        results.append(evaluate_case(case, rows))

    passed = sum(1 for item in results if item["passed"])
    return {
        "total": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "cases": results,
    }


def markdown_table(headers: list[str], rows: list[list[Any]]) -> list[str]:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(str(item) for item in row) + " |")
    return lines


def build_health_markdown(
    *,
    generated_at: str,
    health: dict[str, Any],
    backlog: dict[str, Any],
    compaction_backlog: dict[str, Any] | None,
    benchmark: dict[str, Any] | None,
    source_quality: dict[str, Any],
) -> str:
    benchmark_line = "not run"
    if benchmark:
        benchmark_line = f"{benchmark['passed']}/{benchmark['total']} passed"

    lines = [
        "# LocalMind Health",
        "",
        f"Generated: `{generated_at}`",
        "",
        "## Snapshot",
        f"- API status: `{health.get('status', 'unknown')}`",
        f"- API time: `{health.get('time', 'n/a')}`",
        f"- embedding backlog: `{backlog.get('total', 'n/a')}`",
        f"- compaction backlog: `{(compaction_backlog or {}).get('total', 'n/a')}`",
        f"- retrieval benchmark: `{benchmark_line}`",
        "",
        "## Embedding Backlog",
    ]
    backlog_rows = backlog.get("by_source_status", [])
    if backlog_rows:
        lines.extend(
            markdown_table(
                ["source", "status", "count"],
                [[row["source"], row["ingest_status"], row["count"]] for row in backlog_rows],
            )
        )
    else:
        lines.append("- no backlog")

    lines.extend(["", "## Compaction Backlog"])
    compaction_rows = (compaction_backlog or {}).get("by_source_type", [])
    if compaction_rows:
        lines.extend(
            markdown_table(
                ["source", "note_type", "count"],
                [[row["source"], row["note_type"], row["count"]] for row in compaction_rows[:12]],
            )
        )
    else:
        lines.append("- no compaction backlog")

    lines.extend(["", "## Latest Errors"])
    errors = source_quality.get("latest_errors", [])
    if errors:
        for item in errors[:5]:
            lines.append(f"- `{item['created_at']}` `{item['source']}` `{item['event_type']}` `{item.get('note_id') or 'n/a'}`")
    else:
        lines.append("- no recent failed/error audit events")

    if benchmark and benchmark["failed"]:
        lines.extend(["", "## Benchmark Failures"])
        for item in benchmark["cases"]:
            if not item["passed"]:
                lines.append(f"- `{item['name']}`: {item['query']}")

    return "\n".join(lines).strip() + "\n"


def build_sources_markdown(*, generated_at: str, source_quality: dict[str, Any]) -> str:
    sources = source_quality.get("sources", [])
    rows = []
    for item in sources:
        rows.append(
            [
                item["source"],
                item["total"],
                item["recent"],
                item["missing_embeddings"],
                f"{item['missing_embedding_ratio']:.2%}",
                item["promoted"],
                item["needs_review"],
                item["archived"],
                item.get("latest_created_at") or "n/a",
            ]
        )

    lines = [
        "# LocalMind Sources",
        "",
        f"Generated: `{generated_at}`",
        f"Window: `{source_quality.get('window_days', 7)}` days",
        "",
        "## Source Quality",
    ]
    if rows:
        lines.extend(
            markdown_table(
                ["source", "total", "recent", "missing", "missing %", "promoted", "review", "archived", "latest"],
                rows,
            )
        )
    else:
        lines.append("- no sources")

    lines.extend(["", "## Note Types"])
    for source in sources:
        lines.append(f"### {source['source']}")
        note_types = source.get("note_types", [])
        if not note_types:
            lines.append("- none")
            continue
        for note_type in note_types[:12]:
            lines.append(f"- `{note_type['note_type']}`: {note_type['count']}")
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def task_line(task: dict[str, Any]) -> str:
    project = f" [{task.get('project')}]" if task.get("project") else ""
    assignee = f" @{task.get('assignee')}" if task.get("assignee") else ""
    return f"- P{task.get('priority')} `{task.get('status')}`{project}{assignee}: {task.get('title')} (`{task.get('id')}`)"


def build_tasks_markdown(
    *,
    generated_at: str,
    ready_tasks: list[dict[str, Any]],
    in_progress_tasks: list[dict[str, Any]],
    blocked_tasks: list[dict[str, Any]],
) -> str:
    lines = [
        "# LocalMind Tasks",
        "",
        f"Generated: `{generated_at}`",
        "",
        "## Ready",
    ]
    lines.extend([task_line(task) for task in ready_tasks] or ["- none"])
    lines.extend(["", "## In Progress"])
    lines.extend([task_line(task) for task in in_progress_tasks] or ["- none"])
    lines.extend(["", "## Blocked"])
    lines.extend([task_line(task) for task in blocked_tasks] or ["- none"])
    return "\n".join(lines).strip() + "\n"


def generate_reports(
    *,
    api_base_url: str,
    api_token: str,
    output_dir: Path,
    cases_path: Path = DEFAULT_CASES_PATH,
    run_benchmark: bool = True,
    days: int = 7,
) -> dict[str, Any]:
    generated_at = datetime.now(timezone.utc).isoformat()
    health = request_json(api_base_url, "/health", api_token=api_token)
    backlog = request_json(api_base_url, "/maintenance/embeddings/backlog", api_token=api_token)
    compaction = request_json(api_base_url, "/maintenance/compaction/backlog?older_than_days=60", api_token=api_token)
    source_quality = request_json(api_base_url, f"/reports/source-quality?days={days}", api_token=api_token)
    ready = request_json(api_base_url, "/tasks/ready?limit=20", api_token=api_token)
    in_progress = request_json(api_base_url, "/tasks?status=in_progress&limit=20", api_token=api_token)
    blocked = request_json(api_base_url, "/tasks?status=blocked&limit=20", api_token=api_token)
    prime = request_json(api_base_url, "/prime?limit=5", api_token=api_token)
    benchmark = run_http_benchmark(api_base_url, api_token, cases_path) if run_benchmark else None

    output_dir.mkdir(parents=True, exist_ok=True)
    health_path = output_dir / "LocalMind Health.md"
    sources_path = output_dir / "LocalMind Sources.md"
    tasks_path = output_dir / "LocalMind Tasks.md"
    prime_path = output_dir / "LocalMind Prime.md"
    health_path.write_text(
        build_health_markdown(
            generated_at=generated_at,
            health=health,
            backlog=backlog,
            compaction_backlog=compaction,
            benchmark=benchmark,
            source_quality=source_quality,
        ),
        encoding="utf-8",
    )
    sources_path.write_text(
        build_sources_markdown(generated_at=generated_at, source_quality=source_quality),
        encoding="utf-8",
    )
    tasks_path.write_text(
        build_tasks_markdown(
            generated_at=generated_at,
            ready_tasks=ready,
            in_progress_tasks=in_progress,
            blocked_tasks=blocked,
        ),
        encoding="utf-8",
    )
    prime_path.write_text(prime.get("markdown", ""), encoding="utf-8")
    return {
        "generated_at": generated_at,
        "output_dir": str(output_dir),
        "written_files": [str(health_path), str(sources_path), str(tasks_path), str(prime_path)],
        "embedding_backlog": backlog.get("total"),
        "benchmark": {"passed": benchmark["passed"], "total": benchmark["total"]} if benchmark else None,
        "sources": len(source_quality.get("sources", [])),
        "ready_tasks": len(ready),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate LocalMind operational markdown reports.")
    parser.add_argument("--api-base-url", default=os.getenv("LOCALMIND_API_URL", DEFAULT_API_BASE_URL))
    parser.add_argument("--api-token", default=os.getenv("LOCALMIND_API_TOKEN"))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--cases", default=str(DEFAULT_CASES_PATH))
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--no-benchmark", action="store_true")
    args = parser.parse_args()

    if not args.api_token:
        raise SystemExit("LocalMind API token is required. Set --api-token or LOCALMIND_API_TOKEN.")

    report = generate_reports(
        api_base_url=args.api_base_url,
        api_token=args.api_token,
        output_dir=Path(args.output_dir).expanduser(),
        cases_path=Path(args.cases),
        run_benchmark=not args.no_benchmark,
        days=args.days,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
