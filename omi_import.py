from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


DEFAULT_OMI_DB_ROOT = Path.home() / "Library" / "Application Support" / "Omi" / "users"
DEFAULT_LOCALMIND_API_URL = "http://127.0.0.1:8765"
OMI_IMPORT_NOTE_TYPE = "memory"
OMI_IMPORT_SOURCE = "omi"
HIGH_VALUE_OMI_CATEGORIES = {"manual", "interesting"}
MIN_INTERESTING_CONFIDENCE = 0.9
LOW_VALUE_MANUAL_PREFIXES = (
    "email from ",
    "receipt from ",
    "invoice from ",
    "payment from ",
)


@dataclass(frozen=True)
class OmiSyncConfig:
    db_path: Path
    api_base_url: str
    api_token: str


def resolve_omi_db_path(db_path: str | None = None) -> Path:
    if db_path:
        candidate = Path(db_path).expanduser()
        if not candidate.exists():
            raise FileNotFoundError(f"Omi DB not found: {candidate}")
        return candidate

    candidates = sorted(
        DEFAULT_OMI_DB_ROOT.glob("*/omi.db"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        raise FileNotFoundError(f"No Omi database found under {DEFAULT_OMI_DB_ROOT}")
    return candidates[0]


def parse_omi_tags(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item).strip() for item in parsed if str(item).strip()]


def parse_omi_timestamp(raw: str | None) -> str | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw).isoformat()
    except ValueError:
        return None


def normalize_source_app(value: str | None) -> str | None:
    if not value:
        return None
    normalized = "_".join(part for part in value.lower().replace("/", " ").split() if part)
    return normalized or None


def is_high_value_omi_memory(row: dict[str, Any]) -> bool:
    category = str(row.get("category") or "").strip().lower()
    content = str(row.get("content") or "").strip()
    if not content:
        return False

    if category == "manual":
        if content.lower().startswith(LOW_VALUE_MANUAL_PREFIXES):
            return False
        return True

    confidence = row.get("confidence")
    confidence_value = float(confidence) if confidence not in (None, "") else 0.0
    reviewed = bool(row.get("reviewed"))
    manually_added = bool(row.get("manuallyAdded"))

    if category == "interesting":
        return confidence_value >= MIN_INTERESTING_CONFIDENCE or reviewed or manually_added

    return reviewed or manually_added


def load_omi_memories(db_path: Path, *, limit: int | None = None) -> list[dict[str, Any]]:
    query = """
        SELECT
            id,
            backendId,
            content,
            category,
            tagsJson,
            visibility,
            reviewed,
            userReview,
            manuallyAdded,
            scoring,
            source,
            conversationId,
            confidence,
            reasoning,
            sourceApp,
            contextSummary,
            currentActivity,
            createdAt,
            updatedAt,
            windowTitle,
            headline
        FROM memories
        WHERE deleted = 0
        ORDER BY datetime(updatedAt) DESC, id DESC
    """
    params: tuple[Any, ...] = ()
    if limit is not None:
        query += " LIMIT ?"
        params = (limit,)

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(query, params).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]


def build_omi_capture_payload(row: dict[str, Any]) -> dict[str, Any]:
    content = str(row.get("content") or "").strip()
    headline = str(row.get("headline") or "").strip()
    if headline and headline.lower() not in content.lower():
        note_content = f"# {headline}\n\n{content}"
    else:
        note_content = content

    category = str(row.get("category") or "").strip().lower() or "manual"
    source_app = normalize_source_app(row.get("sourceApp"))
    tags = ["omi", category]
    if source_app:
        tags.append(source_app)
    tags.extend(parse_omi_tags(row.get("tagsJson")))
    tags = list(dict.fromkeys(tags))

    source_id = row.get("backendId") or row["id"]
    metadata = {
        "omi": {
            "id": row["id"],
            "backend_id": row.get("backendId"),
            "category": row.get("category"),
            "visibility": row.get("visibility"),
            "reviewed": bool(row.get("reviewed")),
            "user_review": row.get("userReview"),
            "manually_added": bool(row.get("manuallyAdded")),
            "scoring": row.get("scoring"),
            "source": row.get("source"),
            "conversation_id": row.get("conversationId"),
            "confidence": row.get("confidence"),
            "reasoning": row.get("reasoning"),
            "source_app": row.get("sourceApp"),
            "context_summary": row.get("contextSummary"),
            "current_activity": row.get("currentActivity"),
            "created_at": row.get("createdAt"),
            "updated_at": row.get("updatedAt"),
            "window_title": row.get("windowTitle"),
            "headline": row.get("headline"),
            "tags": parse_omi_tags(row.get("tagsJson")),
        }
    }

    return {
        "content": note_content,
        "note_type": OMI_IMPORT_NOTE_TYPE,
        "source": OMI_IMPORT_SOURCE,
        "source_ref": f"omi-memory:{source_id}",
        "tags": tags,
        "metadata": metadata,
        "sensitivity": "S0",
        "is_read_only": False,
        "external_updated_at": parse_omi_timestamp(row.get("updatedAt")) or parse_omi_timestamp(row.get("createdAt")),
    }


async def sync_omi_memories_to_localmind(
    *,
    db_path: Path,
    api_base_url: str,
    api_token: str,
    limit: int | None = None,
    dry_run: bool = False,
    include_details: bool = False,
) -> dict[str, Any]:
    rows = load_omi_memories(db_path, limit=limit)
    considered = len(rows)
    imported = 0
    created = 0
    updated = 0
    unchanged = 0
    skipped = 0
    skipped_ids: list[int] = []
    results: list[dict[str, Any]] = []

    filtered_rows = [row for row in rows if is_high_value_omi_memory(row)]
    skipped = considered - len(filtered_rows)
    if dry_run or include_details:
        skipped_ids = [int(row["id"]) for row in rows if not is_high_value_omi_memory(row)]

    if dry_run:
        return {
            "db_path": str(db_path),
            "considered": considered,
            "selected": len(filtered_rows),
            "skipped": skipped,
            "skipped_ids": skipped_ids,
            "results": [build_omi_capture_payload(row) for row in filtered_rows[:10]],
        }

    import httpx

    headers = {"X-Api-Token": api_token, "X-Client-Name": "omi-importer"}
    async with httpx.AsyncClient(timeout=60.0) as client:
        for row in filtered_rows:
            payload = build_omi_capture_payload(row)
            response = await client.post(
                f"{api_base_url.rstrip('/')}/capture",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            result = response.json()
            imported += 1
            status = result.get("status")
            if status == "created":
                created += 1
            elif status == "updated":
                updated += 1
            elif status == "unchanged":
                unchanged += 1
            if include_details:
                results.append(
                    {
                        "id": row["id"],
                        "category": row.get("category"),
                        "source_ref": payload["source_ref"],
                        "status": status,
                        "headline": row.get("headline"),
                    }
                )

    report = {
        "db_path": str(db_path),
        "considered": considered,
        "selected": len(filtered_rows),
        "imported": imported,
        "created": created,
        "updated": updated,
        "unchanged": unchanged,
        "skipped": skipped,
    }
    if include_details:
        report["skipped_ids"] = skipped_ids
        report["results"] = results
    return report


def compact_sync_report(report: dict[str, Any]) -> dict[str, Any]:
    noisy_keys = {"results", "skipped_ids"}
    return {key: value for key, value in report.items() if key not in noisy_keys}
