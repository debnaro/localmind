import hashlib
import json
import os
import re
import unicodedata
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import yaml
from dotenv import load_dotenv

load_dotenv()


class Sensitivity(StrEnum):
    S0 = "S0"
    S1 = "S1"
    S2 = "S2"


class NoteSource(StrEnum):
    MANUAL = "manual"
    OBSIDIAN = "obsidian"
    TELEGRAM = "telegram"
    MCP = "mcp"
    IOS_SHORTCUT = "ios_shortcut"
    OMI = "omi"


NOTE_TYPE_RE = re.compile(r"^[a-z][a-z0-9_:-]{1,49}$")
MOJIBAKE_CHARS_RE = re.compile(r"[�├╛╜╞ΓÇ]")
ATTACHMENT_LINK_LINE_RE = re.compile(r"^\s*-\s*\[\[Prilohy/.*\]\]\s*$", flags=re.MULTILINE)
ATTACHMENT_SECTION_RE = re.compile(r"\n## Prilohy\b.*\Z", flags=re.DOTALL)
MATCH_TEXT_RE = re.compile(r"[^a-z0-9]+")
MAX_EMBEDDING_NOTE_CHARS = 8000
MAX_EMBEDDING_QUERY_CHARS = 2000
EMBEDDING_NOTE_FALLBACK_CHAR_LIMITS = (8000, 4000, 2000, 1000)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().isoformat()


def normalize_text(text: str) -> str:
    return " ".join(text.strip().split())


def strip_diacritics(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def normalize_match_text(text: str) -> str:
    lowered = strip_diacritics(text.lower().replace(".md", " "))
    collapsed = MATCH_TEXT_RE.sub(" ", lowered)
    return normalize_text(collapsed)


def markdown_to_text(text: str) -> str:
    no_frontmatter = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.DOTALL)
    no_code = re.sub(r"```.*?```", " ", no_frontmatter, flags=re.DOTALL)
    no_links = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", no_code)
    no_markers = re.sub(r"[*_`>#-]+", " ", no_links)
    return normalize_text(no_markers)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def extract_urls(text: str) -> list[str]:
    return re.findall(r"https?://[^\s)]+", text)


def parse_json_env(name: str, default: dict[str, str] | None = None) -> dict[str, str]:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default or {}
    return json.loads(raw)


def deserialize_json_field(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def make_json_safe(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): make_json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [make_json_safe(item) for item in value]
    if isinstance(value, tuple):
        return [make_json_safe(item) for item in value]
    return value


def parse_sensitivity(value: str) -> str:
    try:
        return Sensitivity(value).value
    except ValueError as exc:
        raise ValueError(f"Unsupported sensitivity: {value}") from exc


def parse_note_source(value: str) -> str:
    try:
        return NoteSource(value).value
    except ValueError as exc:
        raise ValueError(f"Unsupported note source: {value}") from exc


def parse_note_type(value: str) -> str:
    normalized = value.strip().lower()
    if not NOTE_TYPE_RE.fullmatch(normalized):
        raise ValueError(f"Unsupported note_type: {value}")
    return normalized


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "postgresql://localhost/localmind")
    ollama_url: str = os.getenv("OLLAMA_URL", "http://localhost:11434")
    ollama_model: str = os.getenv("OLLAMA_MODEL", "nomic-embed-text")
    port: int = int(os.getenv("PORT", "8765"))
    brain_api_token: str = os.getenv("LOCALMIND_API_TOKEN", "")
    obsidian_vault_path: str = os.getenv("OBSIDIAN_VAULT_PATH", "").strip()
    obsidian_inbox_dir: str = os.getenv("OBSIDIAN_INBOX_DIR", "Inbox")
    obsidian_daily_notes_dir: str = os.getenv("OBSIDIAN_DAILY_NOTES_DIR", "Daily Notes")
    obsidian_sync_interval_seconds: int = int(os.getenv("OBSIDIAN_SYNC_INTERVAL_SECONDS", "60"))
    mcp_port: int = int(os.getenv("MCP_PORT", "8766"))
    mcp_client_tokens: dict[str, str] = None  # type: ignore[assignment]
    telegram_bot_token: str = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    telegram_allowed_chat_ids: list[str] = None  # type: ignore[assignment]
    telegram_poll_interval_seconds: int = int(os.getenv("TELEGRAM_POLL_INTERVAL_SECONDS", "2"))
    whisper_model: str = os.getenv("WHISPER_MODEL", "mlx-community/whisper-tiny")
    max_telegram_file_bytes: int = int(os.getenv("MAX_TELEGRAM_FILE_BYTES", str(20 * 1024 * 1024)))

    def __post_init__(self):
        object.__setattr__(
            self,
            "mcp_client_tokens",
            parse_json_env("MCP_CLIENT_TOKENS_JSON", {}),
        )
        allowed = [x.strip() for x in os.getenv("TELEGRAM_ALLOWED_CHAT_IDS", "").split(",") if x.strip()]
        object.__setattr__(self, "telegram_allowed_chat_ids", allowed)


SETTINGS = Settings()


db_pool: asyncpg.Pool | None = None
embedding_client: httpx.AsyncClient | None = None
current_actor: ContextVar[str | None] = ContextVar("current_actor", default=None)
current_actor_source: ContextVar[str | None] = ContextVar("current_actor_source", default=None)


async def _init_connection(conn: asyncpg.Connection) -> None:
    await conn.set_type_codec(
        "json",
        encoder=json.dumps,
        decoder=json.loads,
        schema="pg_catalog",
        format="text",
    )
    await conn.set_type_codec(
        "jsonb",
        encoder=json.dumps,
        decoder=json.loads,
        schema="pg_catalog",
        format="text",
    )


async def init_db_pool() -> asyncpg.Pool:
    global db_pool, embedding_client
    if db_pool is None:
        db_pool = await asyncpg.create_pool(
            SETTINGS.database_url,
            min_size=1,
            max_size=10,
            init=_init_connection,
        )
    if embedding_client is None:
        embedding_client = httpx.AsyncClient(timeout=60.0)
    return db_pool


async def close_db_pool() -> None:
    global db_pool, embedding_client
    if db_pool is not None:
        await db_pool.close()
        db_pool = None
    if embedding_client is not None:
        await embedding_client.aclose()
        embedding_client = None


def set_actor(actor: str | None, source: str | None = None) -> tuple[Any, Any]:
    return current_actor.set(actor), current_actor_source.set(source)


def reset_actor(tokens: tuple[Any, Any]) -> None:
    current_actor.reset(tokens[0])
    current_actor_source.reset(tokens[1])


def actor_name(default: str = "system") -> str:
    return current_actor.get() or default


def actor_source(default: str = "internal") -> str:
    return current_actor_source.get() or default


async def get_embedding(text: str) -> list[float]:
    await init_db_pool()
    assert embedding_client is not None
    resp = await embedding_client.post(
        f"{SETTINGS.ollama_url}/api/embeddings",
        json={"model": SETTINGS.ollama_model, "prompt": text},
    )
    resp.raise_for_status()
    data = resp.json()
    embedding = data.get("embedding")
    if not embedding:
        raise RuntimeError("Embedding model returned no embedding")
    return embedding


async def record_audit(
    conn: asyncpg.Connection,
    event_type: str,
    source: str,
    note_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    await conn.execute(
        """
        INSERT INTO audit_log (event_type, actor, actor_source, source, note_id, details)
        VALUES ($1, $2, $3, $4, $5, $6::jsonb)
        """,
        event_type,
        actor_name(),
        actor_source(),
        source,
        note_id,
        json.dumps(details or {}),
    )


def markdown_frontmatter_parts(content: str) -> tuple[dict[str, Any], str]:
    if not content.startswith("---\n"):
        return {}, content

    match = re.match(r"\A---\n(.*?)\n---\n?(.*)\Z", content, flags=re.DOTALL)
    if not match:
        return {}, content

    frontmatter_text, body = match.groups()
    try:
        data = yaml.safe_load(frontmatter_text) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML frontmatter: {exc}") from exc
    if not isinstance(data, dict):
        data = {}
    return data, body


def normalize_tags(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = [raw]
    if isinstance(raw, list):
        normalized: list[str] = []
        seen: set[str] = set()
        for item in raw:
            tag = str(item).strip()
            if not tag or tag in seen:
                continue
            seen.add(tag)
            normalized.append(tag)
        return normalized
    return []


def note_row_to_dict(row: asyncpg.Record) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "content_raw": row["content_raw"],
        "content_clean": row["content_clean"],
        "note_type": row["note_type"],
        "source": row["source"],
        "source_ref": row["source_ref"],
        "tags": normalize_tags(row["tags"]),
        "metadata": deserialize_json_field(row["metadata"]),
        "sensitivity": row["sensitivity"],
        "is_read_only": row["is_read_only"],
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
        "ingested_at": row["ingested_at"].isoformat() if row["ingested_at"] else None,
        "external_updated_at": row["external_updated_at"].isoformat() if row["external_updated_at"] else None,
        "ingest_status": row["ingest_status"],
    }


def source_ref_quality(source_ref: str | None) -> int:
    if not source_ref:
        return 0
    score = 0
    if not MOJIBAKE_CHARS_RE.search(source_ref):
        score += 10
    score -= source_ref.count("Prilohy/")
    return score


def is_attachment_wrapper_note(content: str) -> bool:
    if "## Prilohy" not in content or "[[Prilohy/" not in content:
        return False

    stripped = content.strip()
    if not stripped.startswith("# "):
        return False

    without_attachment_lines = ATTACHMENT_LINK_LINE_RE.sub("", content)
    without_attachment_section = ATTACHMENT_SECTION_RE.sub("", without_attachment_lines)
    meaningful_text = markdown_to_text(without_attachment_section)
    title_match = re.match(r"^\s*#\s+(.+?)\s*$", content, flags=re.MULTILINE)
    title_text = normalize_text(title_match.group(1)) if title_match else ""

    if not meaningful_text:
        return True

    if title_text and meaningful_text == title_text:
        return True

    body_text = meaningful_text
    if title_text and meaningful_text.startswith(title_text):
        body_text = normalize_text(meaningful_text[len(title_text) :])

    return len(body_text) <= 20


def dedupe_note_rows(rows: list[asyncpg.Record]) -> list[asyncpg.Record]:
    deduped: list[asyncpg.Record] = []
    seen_by_hash: dict[str, int] = {}

    for row in rows:
        content_hash = row.get("content_hash") if hasattr(row, "get") else row["content_hash"]
        if not content_hash:
            deduped.append(row)
            continue

        existing_index = seen_by_hash.get(content_hash)
        if existing_index is None:
            seen_by_hash[content_hash] = len(deduped)
            deduped.append(row)
            continue

        existing = deduped[existing_index]
        if source_ref_quality(row["source_ref"]) > source_ref_quality(existing["source_ref"]):
            deduped[existing_index] = row

    return deduped


def should_exclude_obsidian_result(content: str) -> bool:
    return is_attachment_wrapper_note(content)


def cleanup_result_rows(rows: list[asyncpg.Record], *, limit: int) -> list[asyncpg.Record]:
    cleaned: list[asyncpg.Record] = []
    seen_obsidian_hashes: dict[str, int] = {}

    for row in rows:
        source = row.get("source") if hasattr(row, "get") else row["source"]
        if source == NoteSource.OBSIDIAN.value and should_exclude_obsidian_result(row["content_raw"]):
            continue

        content_hash = row.get("content_hash") if hasattr(row, "get") else row["content_hash"]
        if source != NoteSource.OBSIDIAN.value or not content_hash:
            cleaned.append(row)
            continue

        existing_index = seen_obsidian_hashes.get(content_hash)
        if existing_index is None:
            seen_obsidian_hashes[content_hash] = len(cleaned)
            cleaned.append(row)
            continue

        existing = cleaned[existing_index]
        if source_ref_quality(row["source_ref"]) > source_ref_quality(existing["source_ref"]):
            cleaned[existing_index] = row

    return cleaned[:limit]


def query_tokens(query: str) -> list[str]:
    return [token for token in re.findall(r"[a-z0-9]{2,}", query.lower()) if token]


def row_search_text(row: Any) -> str:
    metadata = deserialize_json_field(row.get("metadata")) if hasattr(row, "get") else deserialize_json_field(row["metadata"])
    parts = [
        str(row.get("content_raw") if hasattr(row, "get") else row["content_raw"]),
        str(row.get("source_ref") if hasattr(row, "get") else row["source_ref"]),
    ]
    if isinstance(metadata, dict):
        parts.append(str(metadata.get("obsidian_file_name", "")))
        frontmatter = metadata.get("frontmatter")
        if isinstance(frontmatter, dict):
            parts.append(str(frontmatter.get("title", "")))
    return "\n".join(part for part in parts if part).lower()


def row_title_candidates(row: Any) -> list[str]:
    metadata = deserialize_json_field(row.get("metadata")) if hasattr(row, "get") else deserialize_json_field(row["metadata"])
    candidates: list[str] = []
    source_ref = row.get("source_ref") if hasattr(row, "get") else row["source_ref"]
    content_raw = row.get("content_raw") if hasattr(row, "get") else row["content_raw"]

    if source_ref:
        ref_name = Path(str(source_ref)).name
        if ref_name:
            candidates.append(ref_name)
        candidates.append(str(source_ref))

    if isinstance(metadata, dict):
        file_name = metadata.get("obsidian_file_name")
        if file_name:
            candidates.append(str(file_name))
        frontmatter = metadata.get("frontmatter")
        if isinstance(frontmatter, dict) and frontmatter.get("title"):
            candidates.append(str(frontmatter["title"]))

    title_match = re.match(r"^\s*#\s+(.+?)\s*$", str(content_raw), flags=re.MULTILINE)
    if title_match:
        candidates.append(title_match.group(1))

    normalized_candidates: list[str] = []
    seen = set()
    for candidate in candidates:
        normalized = normalize_match_text(candidate)
        if normalized and normalized not in seen:
            seen.add(normalized)
            normalized_candidates.append(normalized)
    return normalized_candidates


def is_root_note(row: Any) -> bool:
    source_ref = row.get("source_ref") if hasattr(row, "get") else row["source_ref"]
    return bool(source_ref) and "/" not in str(source_ref)


def exact_title_match_score(row: Any, query: str) -> int:
    query_norm = normalize_match_text(query)
    if not query_norm:
        return 0

    query_tokens_set = set(query_norm.split())
    best = 0
    for candidate in row_title_candidates(row):
        candidate_tokens = set(candidate.split())
        root_bonus = 20 if is_root_note(row) else 0
        if candidate == query_norm:
            best = max(best, 400 + root_bonus)
        elif candidate.startswith(query_norm):
            best = max(best, 320 + root_bonus)
        elif query_norm in candidate:
            best = max(best, 260 + root_bonus)
        elif query_tokens_set and query_tokens_set.issubset(candidate_tokens):
            best = max(best, 220 + root_bonus)
    return best


def lexical_match_count(row: Any, query: str) -> int:
    haystack = normalize_match_text(row_search_text(row))
    tokens = normalize_match_text(query).split()
    return sum(1 for token in tokens if token in haystack)


def rerank_search_rows(rows: list[asyncpg.Record], query: str, *, limit: int) -> list[asyncpg.Record]:
    query_norm = normalize_match_text(query)
    tokens = query_norm.split()
    if not tokens:
        return rows[:limit]

    scored = []
    for row in rows:
        lexical_count = lexical_match_count(row, query)
        title_score = exact_title_match_score(row, query)
        similarity = float(row.get("similarity", 0.0) if hasattr(row, "get") else row["similarity"])
        scored.append((row, title_score, lexical_count, similarity))

    if len(tokens) <= 4:
        ranked = sorted(
            scored,
            key=lambda item: (
                -item[1],
                -(220 if item[2] == len(tokens) and len(tokens) > 0 else 0),
                -item[2],
                -item[3],
            ),
        )
        return [row for row, _title_score, _lexical_count, _similarity in ranked[:limit]]

    scored.sort(
        key=lambda item: (
            -item[1],
            -item[2],
            -item[3],
        )
    )
    return [row for row, _title_score, _lexical_count, _similarity in scored[:limit]]


def should_fetch_lexical_obsidian_candidates(query: str, source: str | None) -> bool:
    tokens = normalize_match_text(query).split()
    if not tokens or len(tokens) > 4:
        return False
    return source in (None, NoteSource.OBSIDIAN.value)


def embedding_failed_status(source: str) -> str:
    return "embedding_failed"


def successful_ingest_status(source: str) -> str:
    if source == NoteSource.OBSIDIAN.value:
        return "synced"
    return "captured"


def embedding_input_text(text: str, *, is_query: bool = False) -> str:
    normalized = normalize_text(text)
    max_chars = MAX_EMBEDDING_QUERY_CHARS if is_query else MAX_EMBEDDING_NOTE_CHARS
    if len(normalized) <= max_chars:
        return normalized
    return normalized[:max_chars].rsplit(" ", 1)[0] or normalized[:max_chars]


def embedding_note_input_candidates(text: str) -> list[str]:
    normalized = normalize_text(text)
    if not normalized:
        return [normalized]

    candidates: list[str] = []
    seen: set[str] = set()
    for limit in EMBEDDING_NOTE_FALLBACK_CHAR_LIMITS:
        candidate = normalized
        if len(normalized) > limit:
            candidate = normalized[:limit].rsplit(" ", 1)[0] or normalized[:limit]
        if candidate and candidate not in seen:
            seen.add(candidate)
            candidates.append(candidate)
    if not candidates:
        return [normalized]
    return candidates


async def get_note_embedding(text: str) -> tuple[list[float], int]:
    attempts: list[str] = []
    last_exc: Exception | None = None

    for candidate in embedding_note_input_candidates(text):
        try:
            embedding = await get_embedding(candidate)
            return embedding, len(candidate)
        except Exception as exc:
            last_exc = exc
            attempts.append(f"{len(candidate)} chars: {exc}")

    attempt_summary = "; ".join(attempts) if attempts else "no attempts"
    raise RuntimeError(f"All embedding attempts failed ({attempt_summary})") from last_exc


def format_decision_note(
    *,
    title: str,
    context: str,
    decision: str,
    why: str,
    next_step: str,
) -> str:
    return "\n".join(
        [
            f"# {title.strip()}",
            "",
            "## Context",
            context.strip(),
            "",
            "## Decision",
            decision.strip(),
            "",
            "## Why",
            why.strip(),
            "",
            "## Next",
            next_step.strip(),
        ]
    ).strip()


CONWAY_MEMORY_CATEGORIES = {"trading", "productivity", "health", "meta"}
CONWAY_MEMORY_CONFIDENCE = {"high", "medium", "low"}
PROMOTION_STATUSES = {"promoted", "needs_review", "archived", "neutral"}
PROMOTION_TAGS = {"promoted", "high_signal", "needs_review", "archived"}
TASK_STATUSES = {"open", "in_progress", "blocked", "done", "canceled"}
TASK_LINK_TYPES = {"blocked_by", "relates_to", "duplicates", "supersedes", "parent_of"}
TASK_NOTE_LINK_TYPES = {"relates_to", "evidence", "decision", "source", "context"}
NOTE_LINK_TYPES = {
    "relates_to",
    "duplicates",
    "supersedes",
    "contradicts",
    "supports",
    "replies_to",
    "evidence",
    "decision",
    "source",
    "context",
}
NOTE_LINK_TARGET_TYPES = {"note", "project", "decision", "source", "url", "external"}
NOTE_LINK_DIRECTIONS = {"outgoing", "incoming", "both"}
COMPACTION_DIGEST_NOTE_TYPE = "memory_digest"
COMPACTED_TAG = "compacted"
COMPACTION_TAGS = {"digest", "compaction", COMPACTED_TAG}
DEFAULT_COMPACTION_POLICIES = [
    {"source": NoteSource.TELEGRAM.value, "note_type": "thought", "older_than_days": 60, "limit": 120},
    {"source": NoteSource.OMI.value, "note_type": "memory", "older_than_days": 30, "limit": 120},
    {"source": NoteSource.MCP.value, "note_type": "youtube_summary", "older_than_days": 30, "limit": 80},
]
COMPACTION_TOPIC_KEYWORDS = {
    "trading": ["btc", "eth", "trading", "market", "setup", "sweep", "fvg", "msb", "order block", "liquidity"],
    "open_brain": ["open brain", "obsidian", "mcp", "memory", "retrieval", "embedding"],
    "health": ["sleep", "fasting", "food", "calories", "health", "weight"],
    "productivity": ["focus", "disciplina", "task", "session", "praca", "workflow", "agent"],
    "finance": ["money", "cash", "invest", "portfolio", "tax", "invoice"],
    "travel": ["flight", "hotel", "trip", "itinerary"],
    "ai": ["ai", "agent", "codex", "claude", "chatgpt", "llm", "prompt"],
    "family": ["family", "partner"],
}


def format_conway_memory_atom(
    *,
    content: str,
    category: str,
    confidence: str = "medium",
    evidence: str | None = None,
) -> str:
    category = category.strip().lower()
    confidence = confidence.strip().lower()
    if category not in CONWAY_MEMORY_CATEGORIES:
        raise ValueError(f"Unsupported Conway memory category: {category}")
    if confidence not in CONWAY_MEMORY_CONFIDENCE:
        raise ValueError(f"Unsupported Conway memory confidence: {confidence}")

    lines = [
        content.strip(),
        "",
        f"Category: {category}",
        f"Confidence: {confidence}",
    ]
    if evidence and evidence.strip():
        lines.extend(["", "Evidence:", evidence.strip()])
    return "\n".join(lines).strip()


def parse_task_status(value: str) -> str:
    normalized = value.strip().lower()
    if normalized not in TASK_STATUSES:
        raise ValueError(f"Unsupported task status: {value}")
    return normalized


def parse_task_link_type(value: str) -> str:
    normalized = value.strip().lower()
    if normalized not in TASK_LINK_TYPES:
        raise ValueError(f"Unsupported task link type: {value}")
    return normalized


def parse_task_note_link_type(value: str) -> str:
    normalized = value.strip().lower()
    if normalized not in TASK_NOTE_LINK_TYPES:
        raise ValueError(f"Unsupported task-note link type: {value}")
    return normalized


def parse_note_link_type(value: str) -> str:
    normalized = value.strip().lower()
    if normalized not in NOTE_LINK_TYPES:
        raise ValueError(f"Unsupported note link type: {value}")
    return normalized


def parse_note_link_target_type(value: str) -> str:
    normalized = value.strip().lower()
    if normalized not in NOTE_LINK_TARGET_TYPES:
        raise ValueError(f"Unsupported note link target type: {value}")
    return normalized


def parse_note_link_direction(value: str) -> str:
    normalized = value.strip().lower()
    if normalized not in NOTE_LINK_DIRECTIONS:
        raise ValueError(f"Unsupported note link direction: {value}")
    return normalized


def task_row_to_dict(row: Any) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "title": row["title"],
        "description": row["description"],
        "project": row["project"],
        "status": row["status"],
        "priority": row["priority"],
        "assignee": row["assignee"],
        "tags": normalize_tags(row["tags"]),
        "metadata": deserialize_json_field(row["metadata"]),
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
        "closed_at": row["closed_at"].isoformat() if row["closed_at"] else None,
    }


def task_title_line(task: dict[str, Any]) -> str:
    project = f" [{task['project']}]" if task.get("project") else ""
    assignee = f" @{task['assignee']}" if task.get("assignee") else ""
    return f"- P{task['priority']} `{task['status']}`{project}{assignee}: {task['title']} (`{task['id']}`)"


def note_link_row_to_dict(row: Any) -> dict[str, Any]:
    result = {
        "id": str(row["id"]),
        "from_note_id": str(row["from_note_id"]),
        "to_note_id": str(row["to_note_id"]) if row["to_note_id"] else None,
        "target_type": row["target_type"],
        "target_ref": row["target_ref"],
        "link_type": row["link_type"],
        "strength": float(row["strength"]),
        "reason": row["reason"],
        "created_by": row["created_by"],
        "created_at": row["created_at"].isoformat(),
    }
    if "from_source_ref" in row:
        result["from_note"] = {
            "id": str(row["from_note_id"]),
            "source_ref": row["from_source_ref"],
            "preview": normalize_text(row["from_preview"] or "")[:180],
        }
    if "to_source_ref" in row and row["to_note_id"]:
        result["to_note"] = {
            "id": str(row["to_note_id"]),
            "source_ref": row["to_source_ref"],
            "preview": normalize_text(row["to_preview"] or "")[:180],
        }
    return result


def compaction_policy_key(source: str | None, note_type: str | None) -> str:
    source_part = source or "all"
    type_part = note_type or "all"
    return f"{source_part}:{type_part}"


def detect_compaction_topic(text: str) -> str:
    haystack = normalize_match_text(text)
    for topic, keywords in COMPACTION_TOPIC_KEYWORDS.items():
        if any(normalize_match_text(keyword) in haystack for keyword in keywords):
            return topic
    return "other"


def digest_candidate_preview(row: Any, max_chars: int = 260) -> str:
    content = normalize_text(row["content_raw"] or row["content_clean"] or "")
    if len(content) <= max_chars:
        return content
    return content[:max_chars].rsplit(" ", 1)[0] + "..."


def build_memory_digest_markdown(
    *,
    source: str | None,
    note_type: str | None,
    older_than_days: int,
    rows: list[Any],
) -> str:
    policy = compaction_policy_key(source, note_type)
    grouped: dict[str, list[Any]] = {}
    for row in rows:
        topic = detect_compaction_topic("\n".join([row["content_raw"] or "", row["source_ref"] or "", " ".join(normalize_tags(row["tags"]))]))
        grouped.setdefault(topic, []).append(row)

    lines = [
        f"# Memory Digest: {policy}",
        "",
        f"Generated: `{utc_now_iso()}`",
        f"Source: `{source or 'all'}`",
        f"Note type: `{note_type or 'all'}`",
        f"Window: notes older than `{older_than_days}` days",
        f"Raw notes compacted: `{len(rows)}`",
        "",
        "## How To Use",
        "Use this as the default compact view. Fetch raw notes only when exact wording or source evidence matters.",
        "",
        "## Topic Summary",
    ]

    for topic, topic_rows in sorted(grouped.items(), key=lambda item: (-len(item[1]), item[0])):
        lines.extend(["", f"### {topic} ({len(topic_rows)})"])
        for row in topic_rows[:12]:
            created_at = row["created_at"].date().isoformat() if row["created_at"] else "unknown-date"
            ref = f" `{row['source_ref']}`" if row["source_ref"] else ""
            lines.append(f"- `{created_at}`{ref}: {digest_candidate_preview(row)}")
        if len(topic_rows) > 12:
            lines.append(f"- ...and {len(topic_rows) - 12} more low-level notes in this topic.")

    lines.extend(
        [
            "",
            "## Raw Note IDs",
            ", ".join(f"`{row['id']}`" for row in rows[:80]),
        ]
    )
    if len(rows) > 80:
        lines.append(f"\nAdditional raw IDs omitted from digest display: `{len(rows) - 80}`")
    return "\n".join(lines).strip()


def focus_text(focus: dict[str, Any]) -> str:
    current = focus.get("current")
    if isinstance(current, dict):
        return str(current.get("text") or current.get("title") or current)
    if isinstance(current, str):
        legacy_match = re.search(r"""['"]text['"]\s*:\s*['"]([^'"]+)['"]""", current)
        if legacy_match:
            return legacy_match.group(1)
    return str(current or "No current focus set.")


def format_prime_markdown(prime: dict[str, Any]) -> str:
    lines = [
        f"# LocalMind Prime: {prime.get('project') or 'All Projects'}",
        "",
        f"Generated: `{prime['generated_at']}`",
        "",
        "## Focus",
        focus_text(prime.get("focus", {})),
        "",
        "## Ready Tasks",
    ]
    ready_tasks = prime.get("ready_tasks", [])
    lines.extend([task_title_line(task) for task in ready_tasks] or ["- none"])
    lines.extend(["", "## In Progress"])
    in_progress = prime.get("in_progress_tasks", [])
    lines.extend([task_title_line(task) for task in in_progress] or ["- none"])
    lines.extend(["", "## Blocked"])
    blocked = prime.get("blocked_tasks", [])
    lines.extend([task_title_line(task) for task in blocked] or ["- none"])
    lines.extend(["", "## Recent Decisions"])
    decisions = prime.get("recent_decisions", [])
    if decisions:
        for note in decisions:
            preview = normalize_text(note.get("content", ""))[:180]
            lines.append(f"- `{note['id']}` {preview}")
    else:
        lines.append("- none")
    lines.extend(["", "## Memory Digests"])
    memory_digests = prime.get("memory_digests", [])
    if memory_digests:
        for note in memory_digests:
            preview = normalize_text(note.get("content", ""))[:180]
            lines.append(f"- `{note['id']}` {preview}")
    else:
        lines.append("- none")
    lines.extend(["", "## Health"])
    health = prime.get("source_quality", {})
    for source in health.get("sources", [])[:8]:
        lines.append(
            f"- `{source['source']}` total={source['total']} recent={source['recent']} missing_embeddings={source['missing_embeddings']}"
        )
    return "\n".join(lines).strip() + "\n"


async def capture_note(
    *,
    content: str,
    note_type: str = "thought",
    source: str = "manual",
    source_ref: str | None = None,
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    sensitivity: str = "S0",
    is_read_only: bool = False,
    external_updated_at: datetime | None = None,
    ingest_status: str = "captured",
) -> dict[str, Any]:
    pool = await init_db_pool()
    raw_content = content.strip()
    source = parse_note_source(source)
    note_type = parse_note_type(note_type)
    sensitivity = parse_sensitivity(sensitivity)
    clean = markdown_to_text(raw_content) if source == NoteSource.OBSIDIAN.value else normalize_text(raw_content)
    checksum = sha256_text(clean)
    content_hash = sha256_text(raw_content)
    payload_metadata = make_json_safe(metadata or {})
    tags = tags or []

    async with pool.acquire() as conn:
        if source_ref:
            existing = await conn.fetchrow(
                """
                SELECT id, content_hash
                FROM thoughts
                WHERE source = $1 AND source_ref = $2
                LIMIT 1
                """,
                source,
                source_ref,
            )
            if existing and existing["content_hash"] == content_hash:
                return {"id": str(existing["id"]), "status": "unchanged"}
        else:
            existing = await conn.fetchrow(
                """
                SELECT id
                FROM thoughts
                WHERE checksum = $1 AND source = $2
                ORDER BY created_at DESC
                LIMIT 1
                """,
                checksum,
                source,
            )

        if existing and not source_ref:
            return {
                "id": str(existing["id"]),
                "status": "duplicate",
            }

        embedding_str = None
        embedding_error = None
        try:
            embedding, embedding_chars = await get_note_embedding(clean)
            embedding_str = f"[{','.join(str(x) for x in embedding)}]"
        except Exception as exc:
            embedding_error = str(exc)
            ingest_status = embedding_failed_status(source)
            embedding_chars = None

        if source_ref:
            row = await conn.fetchrow(
                """
                INSERT INTO thoughts (
                    content_raw, content_clean, note_type, source, source_ref,
                    tags, metadata, sensitivity, is_read_only, checksum, content_hash,
                    embedding, ingested_at, external_updated_at, ingest_status
                )
                VALUES (
                    $1, $2, $3, $4, $5,
                    $6, $7::jsonb, $8, $9, $10, $11,
                    $12::vector, NOW(), $13, $14
                )
                ON CONFLICT (source, source_ref) WHERE source_ref IS NOT NULL DO UPDATE
                SET content_raw = EXCLUDED.content_raw,
                    content_clean = EXCLUDED.content_clean,
                    note_type = EXCLUDED.note_type,
                    tags = EXCLUDED.tags,
                    metadata = EXCLUDED.metadata,
                    sensitivity = EXCLUDED.sensitivity,
                    is_read_only = EXCLUDED.is_read_only,
                    checksum = EXCLUDED.checksum,
                    content_hash = EXCLUDED.content_hash,
                    embedding = EXCLUDED.embedding,
                    ingested_at = NOW(),
                    external_updated_at = EXCLUDED.external_updated_at,
                    ingest_status = EXCLUDED.ingest_status,
                    updated_at = NOW()
                RETURNING id, created_at, xmax = 0 AS inserted
                """,
                raw_content,
                clean,
                note_type,
                source,
                source_ref,
                tags,
                json.dumps(payload_metadata),
                sensitivity,
                is_read_only,
                checksum,
                content_hash,
                embedding_str,
                external_updated_at,
                ingest_status,
            )
            await record_audit(
                conn,
                "note.created" if row["inserted"] else "note.updated",
                source,
                str(row["id"]),
                {
                    "source_ref": source_ref,
                    "ingest_status": ingest_status,
                    "embedding_error": embedding_error,
                    "embedding_chars": embedding_chars,
                },
            )
            if embedding_error:
                await record_audit(
                    conn,
                    "note.embedding_failed",
                    source,
                    str(row["id"]),
                    {
                        "source_ref": source_ref,
                        "error": embedding_error,
                    },
                )
            return {
                "id": str(row["id"]),
                "status": "created" if row["inserted"] else "updated",
                "created_at": row["created_at"].isoformat(),
            }

        row = await conn.fetchrow(
            """
            INSERT INTO thoughts (
                content_raw, content_clean, note_type, source, source_ref,
                tags, metadata, sensitivity, is_read_only, checksum, content_hash,
                embedding, ingested_at, external_updated_at, ingest_status
            )
            VALUES (
                $1, $2, $3, $4, $5,
                $6, $7::jsonb, $8, $9, $10, $11,
                $12::vector, NOW(), $13, $14
            )
            RETURNING id, created_at
            """,
            raw_content,
            clean,
            note_type,
            source,
            source_ref,
            tags,
            json.dumps(payload_metadata),
            sensitivity,
            is_read_only,
            checksum,
            content_hash,
            embedding_str,
            external_updated_at,
            ingest_status,
        )
        await record_audit(
            conn,
            "note.created",
            source,
            str(row["id"]),
                {
                    "source_ref": source_ref,
                    "ingest_status": ingest_status,
                    "embedding_error": embedding_error,
                    "embedding_chars": embedding_chars,
                },
            )
        if embedding_error:
            await record_audit(
                conn,
                "note.embedding_failed",
                source,
                str(row["id"]),
                {
                    "source_ref": source_ref,
                    "error": embedding_error,
                },
            )

    return {
        "id": str(row["id"]),
        "status": "created",
        "created_at": row["created_at"].isoformat(),
    }


async def search_notes(
    query: str,
    limit: int = 5,
    note_type: str | None = None,
    source: str | None = None,
    tag: str | None = None,
) -> list[dict[str, Any]]:
    pool = await init_db_pool()
    embedding = await get_embedding(embedding_input_text(query, is_query=True))
    embedding_str = f"[{','.join(str(x) for x in embedding)}]"
    clauses = ["embedding IS NOT NULL"]
    fetch_limit = min(max(limit * 20, 100), 500) if should_fetch_lexical_obsidian_candidates(query, source) else (
        min(max(limit * 10, limit), 200) if source == NoteSource.OBSIDIAN.value else limit
    )
    params: list[Any] = [embedding_str, fetch_limit]
    next_param = 3

    if note_type:
        clauses.append(f"note_type = ${next_param}")
        params.append(note_type)
        next_param += 1
    if source:
        clauses.append(f"source = ${next_param}")
        params.append(source)
        next_param += 1
    if tag:
        clauses.append(f"${next_param} = ANY(tags)")
        params.append(tag.strip())
        next_param += 1

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT id, content_raw, note_type, source, source_ref, tags, metadata, content_hash,
                   sensitivity, created_at, updated_at,
                   1 - (embedding <=> $1::vector) AS similarity
            FROM thoughts
            WHERE {' AND '.join(clauses)}
            ORDER BY embedding <=> $1::vector
            LIMIT $2
            """,
            *params,
        )

        if should_fetch_lexical_obsidian_candidates(query, source):
            token_patterns = [f"%{token}%" for token in normalize_match_text(query).split()]
            lexical_clause_parts = []
            lexical_params: list[Any] = []
            for index, pattern in enumerate(token_patterns, start=1):
                lexical_clause_parts.append(
                    f"""(
                        source_ref ILIKE ${index}
                        OR content_raw ILIKE ${index}
                        OR metadata::text ILIKE ${index}
                    )"""
                )
                lexical_params.append(pattern)

            lexical_filter_parts = ["source = 'obsidian'"]
            lexical_params_offset = len(lexical_params) + 1
            if source == NoteSource.OBSIDIAN.value:
                lexical_filter_parts.append(f"source = ${lexical_params_offset}")
                lexical_params.append(source)
                lexical_params_offset += 1
            if note_type:
                lexical_filter_parts.append(f"note_type = ${lexical_params_offset}")
                lexical_params.append(note_type)
                lexical_params_offset += 1
            if tag:
                lexical_filter_parts.append(f"${lexical_params_offset} = ANY(tags)")
                lexical_params.append(tag.strip())
                lexical_params_offset += 1

            lexical_rows = await conn.fetch(
                f"""
                SELECT id, content_raw, note_type, source, source_ref, tags, metadata, content_hash,
                       sensitivity, created_at, updated_at,
                       0.0::float AS similarity
                FROM thoughts
                WHERE {' AND '.join(lexical_filter_parts)}
                  AND {' AND '.join(lexical_clause_parts)}
                ORDER BY updated_at DESC
                LIMIT 200
                """,
                *lexical_params,
            )
            row_map = {str(row["id"]): row for row in rows}
            for row in lexical_rows:
                row_map.setdefault(str(row["id"]), row)
            rows = list(row_map.values())

    rows = cleanup_result_rows(rows, limit=max(len(rows), limit * 2, limit))
    rows = rerank_search_rows(rows, query, limit=limit)

    return [
        {
            "id": str(row["id"]),
            "content": row["content_raw"],
            "note_type": row["note_type"],
            "source": row["source"],
            "source_ref": row["source_ref"],
            "tags": normalize_tags(row["tags"]),
            "metadata": deserialize_json_field(row["metadata"]),
            "sensitivity": row["sensitivity"],
            "similarity": round(row["similarity"], 3),
            "created_at": row["created_at"].isoformat(),
            "updated_at": row["updated_at"].isoformat(),
        }
        for row in rows
    ]


async def recent_notes(
    limit: int = 20,
    source: str | None = None,
    note_type: str | None = None,
    tag: str | None = None,
) -> list[dict[str, Any]]:
    pool = await init_db_pool()
    fetch_limit = min(max(limit * 10, limit), 200) if source == NoteSource.OBSIDIAN.value else limit
    clauses: list[str] = []
    params: list[Any] = []
    next_param = 1
    if source:
        clauses.append(f"source = ${next_param}")
        params.append(source)
        next_param += 1
    if note_type:
        clauses.append(f"note_type = ${next_param}")
        params.append(note_type)
        next_param += 1
    if tag:
        clauses.append(f"${next_param} = ANY(tags)")
        params.append(tag.strip())
        next_param += 1
    params.append(fetch_limit)
    async with pool.acquire() as conn:
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = await conn.fetch(
            f"""
            SELECT id, content_raw, note_type, source, source_ref, tags, metadata, content_hash, created_at, updated_at
            FROM thoughts
            {where_sql}
            ORDER BY created_at DESC
            LIMIT ${next_param}
            """,
            *params,
        )

    rows = cleanup_result_rows(rows, limit=limit)

    return [
        {
            "id": str(row["id"]),
            "content": row["content_raw"],
            "note_type": row["note_type"],
            "source": row["source"],
            "source_ref": row["source_ref"],
            "tags": normalize_tags(row["tags"]),
            "metadata": deserialize_json_field(row["metadata"]),
            "created_at": row["created_at"].isoformat(),
            "updated_at": row["updated_at"].isoformat(),
        }
        for row in rows
    ]


async def get_note(note_id: str) -> dict[str, Any] | None:
    pool = await init_db_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT id, content_raw, content_clean, note_type, source, source_ref, tags, metadata,
                   sensitivity, is_read_only, created_at, updated_at, ingested_at,
                   external_updated_at, ingest_status
            FROM thoughts
            WHERE id = $1::uuid
            """,
            note_id,
        )
    if not row:
        return None
    return note_row_to_dict(row)


async def update_note_tags(
    note_id: str,
    *,
    add_tags: list[str] | None = None,
    remove_tags: list[str] | None = None,
) -> dict[str, Any] | None:
    pool = await init_db_pool()
    tags_to_add = normalize_tags(add_tags)
    tags_to_remove = set(normalize_tags(remove_tags))

    async with pool.acquire() as conn:
        existing = await conn.fetchrow(
            """
            SELECT id, tags, is_read_only
            FROM thoughts
            WHERE id = $1::uuid
            """,
            note_id,
        )
        if not existing:
            return None
        if existing["is_read_only"]:
            raise ValueError("Cannot modify tags on read-only note")

        current_tags = normalize_tags(existing["tags"])
        updated_tags = [tag for tag in current_tags if tag not in tags_to_remove]
        for tag in tags_to_add:
            if tag not in updated_tags:
                updated_tags.append(tag)

        row = await conn.fetchrow(
            """
            UPDATE thoughts
            SET tags = $2, updated_at = NOW()
            WHERE id = $1::uuid
            RETURNING id, content_raw, content_clean, note_type, source, source_ref, tags, metadata,
                      sensitivity, is_read_only, created_at, updated_at, ingested_at,
                      external_updated_at, ingest_status
            """,
            note_id,
            updated_tags,
        )
        await record_audit(
            conn,
            "note.tags_updated",
            row["source"],
            str(row["id"]),
            {
                "added_tags": tags_to_add,
                "removed_tags": sorted(tags_to_remove),
                "final_tags": updated_tags,
            },
        )
    return note_row_to_dict(row)


async def update_note_promotion(
    note_id: str,
    *,
    status: str,
    reason: str | None = None,
) -> dict[str, Any] | None:
    normalized = status.strip().lower()
    if normalized not in PROMOTION_STATUSES:
        raise ValueError(f"Unsupported promotion status: {status}")

    if normalized == "promoted":
        add_tags = ["promoted", "high_signal"]
        remove_tags = ["needs_review", "archived"]
    elif normalized == "needs_review":
        add_tags = ["needs_review"]
        remove_tags = ["promoted", "high_signal"]
    elif normalized == "archived":
        add_tags = ["archived"]
        remove_tags = ["promoted", "high_signal", "needs_review"]
    else:
        add_tags = []
        remove_tags = sorted(PROMOTION_TAGS)

    note = await update_note_tags(note_id, add_tags=add_tags, remove_tags=remove_tags)
    if not note:
        return None

    pool = await init_db_pool()
    async with pool.acquire() as conn:
        await record_audit(
            conn,
            "note.promotion_updated",
            note["source"],
            note_id,
            {
                "status": normalized,
                "reason": reason,
                "tags": note["tags"],
            },
        )
    return note


async def compaction_backlog(
    *,
    older_than_days: int = 60,
    source: str | None = None,
    note_type: str | None = None,
) -> dict[str, Any]:
    if not source and not note_type:
        policy_rows: list[dict[str, Any]] = []
        total = 0
        for policy in DEFAULT_COMPACTION_POLICIES:
            child = await compaction_backlog(
                older_than_days=policy["older_than_days"],
                source=policy["source"],
                note_type=policy["note_type"],
            )
            for row in child["by_source_type"]:
                row["policy_older_than_days"] = policy["older_than_days"]
                policy_rows.append(row)
            total += child["total"]
        return {
            "mode": "default_policies",
            "older_than_days": older_than_days,
            "source": None,
            "note_type": None,
            "total": total,
            "by_source_type": policy_rows,
        }

    if source:
        source = parse_note_source(source)
    if note_type:
        note_type = parse_note_type(note_type)
    older_than_days = max(1, int(older_than_days))

    clauses = [
        "created_at < NOW() - ($1::int * INTERVAL '1 day')",
        f"note_type <> '{COMPACTION_DIGEST_NOTE_TYPE}'",
        f"NOT ('{COMPACTED_TAG}' = ANY(tags))",
        "length(trim(coalesce(content_clean, content_raw, ''))) > 20",
    ]
    params: list[Any] = [older_than_days]
    next_param = 2
    if source:
        clauses.append(f"source = ${next_param}")
        params.append(source)
        next_param += 1
    if note_type:
        clauses.append(f"note_type = ${next_param}")
        params.append(note_type)

    where_sql = " AND ".join(clauses)
    pool = await init_db_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT source, note_type, count(*) AS count, min(created_at) AS oldest_created_at, max(created_at) AS newest_created_at
            FROM thoughts
            WHERE {where_sql}
            GROUP BY source, note_type
            ORDER BY count(*) DESC, source, note_type
            """,
            *params,
        )
        total = await conn.fetchval(
            f"""
            SELECT count(*)
            FROM thoughts
            WHERE {where_sql}
            """,
            *params,
        )

    return {
        "older_than_days": older_than_days,
        "source": source,
        "note_type": note_type,
        "total": int(total or 0),
        "by_source_type": [
            {
                "source": row["source"],
                "note_type": row["note_type"],
                "count": row["count"],
                "oldest_created_at": row["oldest_created_at"].isoformat() if row["oldest_created_at"] else None,
                "newest_created_at": row["newest_created_at"].isoformat() if row["newest_created_at"] else None,
            }
            for row in rows
        ],
    }


async def compact_notes(
    *,
    source: str,
    note_type: str | None = None,
    older_than_days: int = 60,
    limit: int = 100,
) -> dict[str, Any]:
    source = parse_note_source(source)
    if note_type:
        note_type = parse_note_type(note_type)
    older_than_days = max(1, int(older_than_days))
    limit = max(1, min(int(limit), 500))

    clauses = [
        "source = $1",
        "created_at < NOW() - ($2::int * INTERVAL '1 day')",
        f"note_type <> '{COMPACTION_DIGEST_NOTE_TYPE}'",
        f"NOT ('{COMPACTED_TAG}' = ANY(tags))",
        "length(trim(coalesce(content_clean, content_raw, ''))) > 20",
    ]
    params: list[Any] = [source, older_than_days]
    next_param = 3
    if note_type:
        clauses.append(f"note_type = ${next_param}")
        params.append(note_type)
        next_param += 1
    params.append(limit)

    pool = await init_db_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT id, content_raw, content_clean, note_type, source, source_ref, tags, metadata, created_at
            FROM thoughts
            WHERE {" AND ".join(clauses)}
            ORDER BY created_at ASC
            LIMIT ${next_param}
            """,
            *params,
        )

    if not rows:
        return {
            "status": "empty",
            "source": source,
            "note_type": note_type,
            "older_than_days": older_than_days,
            "selected": 0,
            "digest_id": None,
        }

    digest_content = build_memory_digest_markdown(
        source=source,
        note_type=note_type,
        older_than_days=older_than_days,
        rows=list(rows),
    )
    raw_note_ids = [str(row["id"]) for row in rows]
    ids_hash = sha256_text("|".join(raw_note_ids))[:16]
    policy = compaction_policy_key(source, note_type)
    digest_tags = [
        "digest",
        "compaction",
        f"digest_source:{source}",
        *( [f"digest_note_type:{note_type}"] if note_type else [] ),
    ]
    result = await capture_note(
        content=digest_content,
        note_type=COMPACTION_DIGEST_NOTE_TYPE,
        source=NoteSource.MCP.value,
        source_ref=f"compaction/{policy}/{ids_hash}",
        tags=digest_tags,
        metadata={
            "capture_via": "compaction",
            "digest_source": source,
            "digest_note_type": note_type,
            "older_than_days": older_than_days,
            "raw_note_count": len(raw_note_ids),
            "raw_note_ids": raw_note_ids,
        },
        sensitivity="S0",
        ingest_status="captured",
    )

    digest_id = result.get("id")
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE thoughts
            SET tags = ARRAY(
                    SELECT DISTINCT tag
                    FROM unnest(tags || $2::text[]) AS tag
                    WHERE tag <> ''
                ),
                updated_at = NOW()
            WHERE id = ANY($1::uuid[])
            """,
            raw_note_ids,
            [COMPACTED_TAG, f"compacted_by:{digest_id}"],
        )
        await record_audit(
            conn,
            "compaction.created",
            "compaction",
            digest_id,
            {
                "source": source,
                "note_type": note_type,
                "older_than_days": older_than_days,
                "selected": len(raw_note_ids),
                "raw_note_ids": raw_note_ids,
            },
        )

    return {
        "status": result.get("status", "created"),
        "source": source,
        "note_type": note_type,
        "older_than_days": older_than_days,
        "selected": len(raw_note_ids),
        "digest_id": digest_id,
        "source_ref": f"compaction/{policy}/{ids_hash}",
    }


async def run_default_compaction() -> dict[str, Any]:
    results = []
    for policy in DEFAULT_COMPACTION_POLICIES:
        results.append(await compact_notes(**policy))
    return {
        "policies": len(DEFAULT_COMPACTION_POLICIES),
        "digests_created_or_found": sum(1 for item in results if item.get("digest_id")),
        "selected": sum(int(item.get("selected") or 0) for item in results),
        "results": results,
    }


async def create_task(
    *,
    title: str,
    project: str = "",
    description: str = "",
    priority: int = 3,
    status: str = "open",
    assignee: str | None = None,
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    blocked_by: list[str] | None = None,
) -> dict[str, Any]:
    title = title.strip()
    if not title:
        raise ValueError("Task title is required")
    normalized_status = parse_task_status(status)
    normalized_tags = normalize_tags(tags)
    priority = max(1, min(int(priority), 5))
    payload_metadata = make_json_safe(metadata or {})
    pool = await init_db_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO brain_tasks (title, description, project, status, priority, assignee, tags, metadata)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb)
            RETURNING id, title, description, project, status, priority, assignee, tags, metadata,
                      created_at, updated_at, closed_at
            """,
            title,
            description.strip(),
            project.strip(),
            normalized_status,
            priority,
            assignee.strip() if assignee else None,
            normalized_tags,
            json.dumps(payload_metadata),
        )
        task = task_row_to_dict(row)
        for dependency_id in blocked_by or []:
            await conn.execute(
                """
                INSERT INTO brain_task_links (from_task_id, to_task_id, link_type)
                VALUES ($1::uuid, $2::uuid, 'blocked_by')
                ON CONFLICT (from_task_id, to_task_id, link_type) DO NOTHING
                """,
                task["id"],
                dependency_id,
            )
        await record_audit(conn, "task.created", "task", task["id"], {"project": task["project"], "status": task["status"]})
    return task


async def get_task(task_id: str) -> dict[str, Any] | None:
    pool = await init_db_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT id, title, description, project, status, priority, assignee, tags, metadata,
                   created_at, updated_at, closed_at
            FROM brain_tasks
            WHERE id = $1::uuid
            """,
            task_id,
        )
    return task_row_to_dict(row) if row else None


async def list_tasks(
    *,
    project: str | None = None,
    status: str | None = None,
    assignee: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    pool = await init_db_pool()
    clauses: list[str] = []
    params: list[Any] = []
    next_param = 1
    if project:
        clauses.append(f"project = ${next_param}")
        params.append(project.strip())
        next_param += 1
    if status:
        clauses.append(f"status = ${next_param}")
        params.append(parse_task_status(status))
        next_param += 1
    if assignee:
        clauses.append(f"assignee = ${next_param}")
        params.append(assignee.strip())
        next_param += 1
    params.append(max(1, min(limit, 200)))
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT id, title, description, project, status, priority, assignee, tags, metadata,
                   created_at, updated_at, closed_at
            FROM brain_tasks
            {where_sql}
            ORDER BY
                CASE status
                    WHEN 'in_progress' THEN 0
                    WHEN 'blocked' THEN 1
                    WHEN 'open' THEN 2
                    ELSE 3
                END,
                priority ASC,
                updated_at DESC
            LIMIT ${next_param}
            """,
            *params,
        )
    return [task_row_to_dict(row) for row in rows]


async def ready_tasks(project: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
    pool = await init_db_pool()
    params: list[Any] = [max(1, min(limit, 100))]
    project_clause = ""
    if project:
        project_clause = "AND t.project = $2"
        params.append(project.strip())
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT t.id, t.title, t.description, t.project, t.status, t.priority, t.assignee, t.tags, t.metadata,
                   t.created_at, t.updated_at, t.closed_at
            FROM brain_tasks t
            WHERE t.status = 'open'
              {project_clause}
              AND NOT EXISTS (
                  SELECT 1
                  FROM brain_task_links l
                  JOIN brain_tasks blocker ON blocker.id = l.to_task_id
                  WHERE l.from_task_id = t.id
                    AND l.link_type = 'blocked_by'
                    AND blocker.status NOT IN ('done', 'canceled')
              )
            ORDER BY t.priority ASC, t.updated_at DESC
            LIMIT $1
            """,
            *params,
        )
    return [task_row_to_dict(row) for row in rows]


async def update_task_status(
    task_id: str,
    *,
    status: str,
    assignee: str | None = None,
    completion_note: str | None = None,
) -> dict[str, Any] | None:
    normalized_status = parse_task_status(status)
    pool = await init_db_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            UPDATE brain_tasks
            SET status = $2,
                assignee = COALESCE($3, assignee),
                metadata = CASE
                    WHEN $4::text IS NULL THEN metadata
                    ELSE metadata || jsonb_build_object('completion_note', $4::text)
                END,
                closed_at = CASE WHEN $2 IN ('done', 'canceled') THEN NOW() ELSE NULL END,
                updated_at = NOW()
            WHERE id = $1::uuid
            RETURNING id, title, description, project, status, priority, assignee, tags, metadata,
                      created_at, updated_at, closed_at
            """,
            task_id,
            normalized_status,
            assignee.strip() if assignee else None,
            completion_note.strip() if completion_note else None,
        )
        if not row:
            return None
        await record_audit(
            conn,
            "task.status_updated",
            "task",
            str(row["id"]),
            {"status": normalized_status, "assignee": assignee, "completion_note": completion_note},
        )
    return task_row_to_dict(row)


async def claim_task(task_id: str, assignee: str) -> dict[str, Any] | None:
    return await update_task_status(task_id, status="in_progress", assignee=assignee)


async def close_task(task_id: str, completion_note: str | None = None) -> dict[str, Any] | None:
    return await update_task_status(task_id, status="done", completion_note=completion_note)


async def link_tasks(from_task_id: str, to_task_id: str, link_type: str = "relates_to") -> dict[str, Any]:
    normalized = parse_task_link_type(link_type)
    pool = await init_db_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO brain_task_links (from_task_id, to_task_id, link_type)
            VALUES ($1::uuid, $2::uuid, $3)
            ON CONFLICT (from_task_id, to_task_id, link_type) DO UPDATE
            SET link_type = EXCLUDED.link_type
            RETURNING id, from_task_id, to_task_id, link_type, created_at
            """,
            from_task_id,
            to_task_id,
            normalized,
        )
        await record_audit(
            conn,
            "task.linked",
            "task",
            from_task_id,
            {"to_task_id": to_task_id, "link_type": normalized},
        )
    return {
        "id": str(row["id"]),
        "from_task_id": str(row["from_task_id"]),
        "to_task_id": str(row["to_task_id"]),
        "link_type": row["link_type"],
        "created_at": row["created_at"].isoformat(),
    }


async def link_task_note(task_id: str, note_id: str, link_type: str = "relates_to") -> dict[str, Any]:
    normalized = parse_task_note_link_type(link_type)
    pool = await init_db_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO brain_task_note_links (task_id, note_id, link_type)
            VALUES ($1::uuid, $2::uuid, $3)
            ON CONFLICT (task_id, note_id, link_type) DO UPDATE
            SET link_type = EXCLUDED.link_type
            RETURNING id, task_id, note_id, link_type, created_at
            """,
            task_id,
            note_id,
            normalized,
        )
        await record_audit(
            conn,
            "task.note_linked",
            "task",
            task_id,
            {"note_id": note_id, "link_type": normalized},
        )
    return {
        "id": str(row["id"]),
        "task_id": str(row["task_id"]),
        "note_id": str(row["note_id"]),
        "link_type": row["link_type"],
        "created_at": row["created_at"].isoformat(),
    }


async def link_notes(
    from_note_id: str,
    *,
    to_note_id: str | None = None,
    link_type: str = "relates_to",
    target_type: str = "note",
    target_ref: str | None = None,
    strength: float = 1.0,
    reason: str | None = None,
) -> dict[str, Any]:
    normalized_link_type = parse_note_link_type(link_type)
    normalized_target_type = parse_note_link_target_type(target_type)
    normalized_strength = max(0.0, min(float(strength), 1.0))
    clean_reason = normalize_text(reason or "")
    clean_target_ref = normalize_text(target_ref or "") or None

    if normalized_target_type == "note":
        if not to_note_id:
            raise ValueError("to_note_id is required when target_type is note")
        clean_target_ref = None
    else:
        if not clean_target_ref:
            raise ValueError("target_ref is required when target_type is not note")
        to_note_id = None

    pool = await init_db_pool()
    async with pool.acquire() as conn:
        try:
            if normalized_target_type == "note":
                row = await conn.fetchrow(
                    """
                    INSERT INTO brain_note_links (
                        from_note_id, to_note_id, target_type, target_ref,
                        link_type, strength, reason, created_by
                    )
                    VALUES ($1::uuid, $2::uuid, 'note', NULL, $3, $4, $5, $6)
                    ON CONFLICT (from_note_id, to_note_id, link_type)
                        WHERE target_type = 'note'
                    DO UPDATE
                    SET strength = EXCLUDED.strength,
                        reason = EXCLUDED.reason,
                        created_by = EXCLUDED.created_by
                    RETURNING id, from_note_id, to_note_id, target_type, target_ref,
                              link_type, strength, reason, created_by, created_at
                    """,
                    from_note_id,
                    to_note_id,
                    normalized_link_type,
                    normalized_strength,
                    clean_reason,
                    actor_name(),
                )
            else:
                row = await conn.fetchrow(
                    """
                    INSERT INTO brain_note_links (
                        from_note_id, to_note_id, target_type, target_ref,
                        link_type, strength, reason, created_by
                    )
                    VALUES ($1::uuid, NULL, $2, $3, $4, $5, $6, $7)
                    ON CONFLICT (from_note_id, target_type, target_ref, link_type)
                        WHERE target_type <> 'note'
                    DO UPDATE
                    SET strength = EXCLUDED.strength,
                        reason = EXCLUDED.reason,
                        created_by = EXCLUDED.created_by
                    RETURNING id, from_note_id, to_note_id, target_type, target_ref,
                              link_type, strength, reason, created_by, created_at
                    """,
                    from_note_id,
                    normalized_target_type,
                    clean_target_ref,
                    normalized_link_type,
                    normalized_strength,
                    clean_reason,
                    actor_name(),
                )
        except asyncpg.ForeignKeyViolationError as exc:
            raise ValueError("Note not found") from exc

        await record_audit(
            conn,
            "note.linked",
            "note_link",
            from_note_id,
            {
                "to_note_id": to_note_id,
                "target_type": normalized_target_type,
                "target_ref": clean_target_ref,
                "link_type": normalized_link_type,
                "strength": normalized_strength,
                "reason": clean_reason,
            },
        )
    return note_link_row_to_dict(row)


async def list_note_links(
    note_id: str,
    *,
    direction: str = "both",
    link_type: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    normalized_direction = parse_note_link_direction(direction)
    normalized_link_type = parse_note_link_type(link_type) if link_type else None
    clauses: list[str] = []
    params: list[Any] = [note_id]
    next_param = 2

    if normalized_direction == "outgoing":
        clauses.append("l.from_note_id = $1::uuid")
    elif normalized_direction == "incoming":
        clauses.append("l.to_note_id = $1::uuid")
    else:
        clauses.append("(l.from_note_id = $1::uuid OR l.to_note_id = $1::uuid)")

    if normalized_link_type:
        clauses.append(f"l.link_type = ${next_param}")
        params.append(normalized_link_type)
        next_param += 1

    params.append(max(1, min(limit, 200)))
    pool = await init_db_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT l.id, l.from_note_id, l.to_note_id, l.target_type, l.target_ref,
                   l.link_type, l.strength, l.reason, l.created_by, l.created_at,
                   from_note.source_ref AS from_source_ref,
                   left(from_note.content_raw, 220) AS from_preview,
                   to_note.source_ref AS to_source_ref,
                   left(to_note.content_raw, 220) AS to_preview
            FROM brain_note_links l
            JOIN thoughts from_note ON from_note.id = l.from_note_id
            LEFT JOIN thoughts to_note ON to_note.id = l.to_note_id
            WHERE {" AND ".join(clauses)}
            ORDER BY l.created_at DESC
            LIMIT ${next_param}
            """,
            *params,
        )
    return [note_link_row_to_dict(row) for row in rows]


async def list_target_note_links(
    *,
    target_type: str,
    target_ref: str,
    link_type: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    normalized_target_type = parse_note_link_target_type(target_type)
    if normalized_target_type == "note":
        raise ValueError("Use list_note_links for note targets")
    clean_target_ref = normalize_text(target_ref)
    if not clean_target_ref:
        raise ValueError("target_ref is required")
    normalized_link_type = parse_note_link_type(link_type) if link_type else None
    params: list[Any] = [normalized_target_type, clean_target_ref]
    clauses = ["l.target_type = $1", "l.target_ref = $2"]
    next_param = 3
    if normalized_link_type:
        clauses.append(f"l.link_type = ${next_param}")
        params.append(normalized_link_type)
        next_param += 1
    params.append(max(1, min(limit, 200)))

    pool = await init_db_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT l.id, l.from_note_id, l.to_note_id, l.target_type, l.target_ref,
                   l.link_type, l.strength, l.reason, l.created_by, l.created_at,
                   from_note.source_ref AS from_source_ref,
                   left(from_note.content_raw, 220) AS from_preview,
                   NULL::text AS to_source_ref,
                   NULL::text AS to_preview
            FROM brain_note_links l
            JOIN thoughts from_note ON from_note.id = l.from_note_id
            WHERE {" AND ".join(clauses)}
            ORDER BY l.created_at DESC
            LIMIT ${next_param}
            """,
            *params,
        )
    return [note_link_row_to_dict(row) for row in rows]


async def brain_prime(project: str | None = None, query: str | None = None, limit: int = 5) -> dict[str, Any]:
    focus = await get_brain_state("focus")
    goals = await get_brain_state("goals")
    source_quality = await source_quality_report(days=7)
    ready = await ready_tasks(project=project, limit=limit)
    in_progress = await list_tasks(project=project, status="in_progress", limit=limit)
    blocked = await list_tasks(project=project, status="blocked", limit=limit)
    decisions = await recent_notes(limit=limit, source=NoteSource.MCP.value, note_type="decision")
    memory_digests = await recent_notes(limit=limit, source=NoteSource.MCP.value, note_type=COMPACTION_DIGEST_NOTE_TYPE)
    conway_memories = await recent_notes(limit=limit, source=NoteSource.MCP.value, note_type="conway_memory")
    relevant_notes: list[dict[str, Any]] = []
    if query:
        relevant_notes = await search_notes(query, limit=limit)
    elif project:
        try:
            relevant_notes = await search_notes(project, limit=limit)
        except Exception:
            relevant_notes = []

    prime = {
        "generated_at": utc_now_iso(),
        "project": project or "",
        "query": query or "",
        "focus": focus,
        "goals": goals,
        "ready_tasks": ready,
        "in_progress_tasks": in_progress,
        "blocked_tasks": blocked,
        "recent_decisions": decisions,
        "memory_digests": memory_digests,
        "recent_conway_memories": conway_memories,
        "relevant_notes": relevant_notes,
        "source_quality": source_quality,
    }
    prime["markdown"] = format_prime_markdown(prime)
    return prime


async def source_quality_report(days: int = 7) -> dict[str, Any]:
    pool = await init_db_pool()
    days = max(1, min(days, 365))
    async with pool.acquire() as conn:
        source_rows = await conn.fetch(
            """
            SELECT source,
                   count(*) AS total,
                   count(*) FILTER (WHERE embedding IS NULL AND coalesce(length(btrim(content_clean)), 0) > 0) AS missing_embeddings,
                   count(*) FILTER (WHERE created_at >= NOW() - ($1::int * INTERVAL '1 day')) AS recent,
                   count(*) FILTER (WHERE 'promoted' = ANY(tags)) AS promoted,
                   count(*) FILTER (WHERE 'high_signal' = ANY(tags)) AS high_signal,
                   count(*) FILTER (WHERE 'needs_review' = ANY(tags)) AS needs_review,
                   count(*) FILTER (WHERE 'archived' = ANY(tags)) AS archived,
                   max(created_at) AS latest_created_at
            FROM thoughts
            GROUP BY source
            ORDER BY total DESC, source
            """,
            days,
        )
        note_type_rows = await conn.fetch(
            """
            SELECT source, note_type, count(*) AS count
            FROM thoughts
            GROUP BY source, note_type
            ORDER BY source, count DESC, note_type
            """
        )
        error_rows = await conn.fetch(
            """
            SELECT event_type, source, note_id, details, created_at
            FROM audit_log
            WHERE event_type LIKE '%%failed%%' OR event_type LIKE '%%error%%'
            ORDER BY created_at DESC
            LIMIT 10
            """
        )

    source_note_types: dict[str, list[dict[str, Any]]] = {}
    for row in note_type_rows:
        source_note_types.setdefault(row["source"], []).append(
            {
                "note_type": row["note_type"],
                "count": row["count"],
            }
        )

    sources = []
    for row in source_rows:
        total = row["total"] or 0
        missing = row["missing_embeddings"] or 0
        sources.append(
            {
                "source": row["source"],
                "total": total,
                "missing_embeddings": missing,
                "missing_embedding_ratio": round(missing / total, 4) if total else 0,
                "recent_days": days,
                "recent": row["recent"] or 0,
                "promoted": row["promoted"] or 0,
                "high_signal": row["high_signal"] or 0,
                "needs_review": row["needs_review"] or 0,
                "archived": row["archived"] or 0,
                "latest_created_at": row["latest_created_at"].isoformat() if row["latest_created_at"] else None,
                "note_types": source_note_types.get(row["source"], []),
            }
        )

    return {
        "window_days": days,
        "sources": sources,
        "latest_errors": [
            {
                "event_type": row["event_type"],
                "source": row["source"],
                "note_id": str(row["note_id"]) if row["note_id"] else None,
                "details": deserialize_json_field(row["details"]),
                "created_at": row["created_at"].isoformat(),
            }
            for row in error_rows
        ],
    }


async def embedding_backlog(source: str | None = None) -> dict[str, Any]:
    pool = await init_db_pool()
    params: list[Any] = []
    source_clause = ""
    non_empty_clause = "AND coalesce(length(btrim(content_clean)), 0) > 0"
    if source:
        source_clause = "AND source = $1"
        params.append(source)

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT source, ingest_status, count(*) AS count
            FROM thoughts
            WHERE embedding IS NULL {non_empty_clause} {source_clause}
            GROUP BY source, ingest_status
            ORDER BY source, ingest_status
            """,
            *params,
        )
        total = await conn.fetchval(
            f"""
            SELECT count(*)
            FROM thoughts
            WHERE embedding IS NULL {non_empty_clause} {source_clause}
            """,
            *params,
        )

    return {
        "total": total,
        "by_source_status": [
            {
                "source": row["source"],
                "ingest_status": row["ingest_status"],
                "count": row["count"],
            }
            for row in rows
        ],
    }


async def retry_missing_embeddings(limit: int = 25, source: str | None = None) -> dict[str, Any]:
    pool = await init_db_pool()
    params: list[Any] = [limit]
    source_clause = ""
    non_empty_clause = "AND coalesce(length(btrim(content_clean)), 0) > 0"
    if source:
        source_clause = "AND source = $2"
        params.append(source)

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT id, source, source_ref, content_raw, content_clean, ingest_status
            FROM thoughts
            WHERE embedding IS NULL {non_empty_clause} {source_clause}
            ORDER BY
                CASE WHEN ingest_status = 'embedding_failed' THEN 0 ELSE 1 END,
                updated_at DESC
            LIMIT $1
            """,
            *params,
        )

        succeeded = 0
        failed = 0
        retried: list[dict[str, Any]] = []
        failed_items: list[dict[str, str]] = []

        for row in rows:
            text = row["content_clean"] or normalize_text(row["content_raw"])
            try:
                embedding, embedding_chars = await get_note_embedding(text)
                embedding_str = f"[{','.join(str(x) for x in embedding)}]"
                new_status = successful_ingest_status(row["source"])
                await conn.execute(
                    """
                    UPDATE thoughts
                    SET embedding = $2::vector,
                        ingest_status = $3,
                        updated_at = NOW()
                    WHERE id = $1
                    """,
                    row["id"],
                    embedding_str,
                    new_status,
                )
                await record_audit(
                    conn,
                    "note.embedding_retried",
                    row["source"],
                    str(row["id"]),
                    {
                        "source_ref": row["source_ref"],
                        "ingest_status": new_status,
                        "embedding_chars": embedding_chars,
                    },
                )
                succeeded += 1
                retried.append(
                    {
                        "id": str(row["id"]),
                        "source": row["source"],
                        "source_ref": row["source_ref"],
                        "status": "retried",
                    }
                )
            except Exception as exc:
                await conn.execute(
                    """
                    UPDATE thoughts
                    SET ingest_status = 'embedding_failed',
                        updated_at = NOW()
                    WHERE id = $1
                    """,
                    row["id"],
                )
                await record_audit(
                    conn,
                    "note.embedding_retry_failed",
                    row["source"],
                    str(row["id"]),
                    {"source_ref": row["source_ref"], "error": str(exc)},
                )
                failed += 1
                failed_items.append(
                    {
                        "id": str(row["id"]),
                        "source": row["source"],
                        "source_ref": row["source_ref"] or "",
                        "error": str(exc),
                    }
                )

    return {
        "selected": len(rows),
        "succeeded": succeeded,
        "failed": failed,
        "retried": retried,
        "failed_items": failed_items,
    }


async def get_brain_state(key: str) -> dict[str, Any]:
    pool = await init_db_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT value FROM brain_state WHERE key = $1", key)
    return deserialize_json_field(row["value"]) if row else {}


async def update_brain_state(key: str, value: dict[str, Any]) -> dict[str, Any]:
    pool = await init_db_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO brain_state (key, value, updated_at)
            VALUES ($1, $2::jsonb, NOW())
            ON CONFLICT (key) DO UPDATE
            SET value = EXCLUDED.value, updated_at = NOW()
            """,
            key,
            json.dumps(value),
        )
        await record_audit(conn, "state.updated", "brain_state", details={"key": key})
    return value


def allowed_obsidian_dirs() -> list[Path]:
    if not SETTINGS.obsidian_vault_path:
        return []
    root = Path(SETTINGS.obsidian_vault_path).expanduser()
    return [
        root / SETTINGS.obsidian_inbox_dir,
        root / SETTINGS.obsidian_daily_notes_dir,
        root / "Omi",
        root / "02 Oblasti",
        root / "03 Zdroje",
    ]


def allowed_obsidian_files() -> list[Path]:
    if not SETTINGS.obsidian_vault_path:
        return []
    root = Path(SETTINGS.obsidian_vault_path).expanduser()
    return sorted(path for path in root.glob("*.md") if path.is_file())


async def sync_obsidian_notes() -> dict[str, Any]:
    root = Path(SETTINGS.obsidian_vault_path).expanduser()
    allowed_dirs = allowed_obsidian_dirs()
    allowed_files = allowed_obsidian_files()
    if not root.exists():
        raise FileNotFoundError(f"Obsidian vault path does not exist: {root}")

    processed = 0
    created = 0
    updated = 0
    unchanged = 0
    skipped = 0
    ignored = 0
    indexed_files: list[str] = []
    failed_files: list[dict[str, str]] = []
    ignored_files: list[str] = []

    async def ingest_path(path: Path) -> None:
        nonlocal processed, created, updated, unchanged, skipped
        rel_path = path.relative_to(root).as_posix()
        try:
            content = path.read_text(encoding="utf-8")
            frontmatter, body = markdown_frontmatter_parts(content)
            tags = normalize_tags(frontmatter.get("tags"))
            note_type = str(frontmatter.get("note_type") or ("daily_note" if SETTINGS.obsidian_daily_notes_dir in rel_path else "note"))
            metadata = {
                "frontmatter": frontmatter,
                "vault_relative_path": rel_path,
                "obsidian_file_name": path.name,
            }
            result = await capture_note(
                content=body,
                note_type=note_type,
                source=NoteSource.OBSIDIAN.value,
                source_ref=rel_path,
                tags=tags,
                metadata=metadata,
                sensitivity=str(frontmatter.get("sensitivity", Sensitivity.S0.value)),
                is_read_only=bool(frontmatter.get("is_read_only", False)),
                external_updated_at=datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc),
                ingest_status="synced",
            )
            processed += 1
            indexed_files.append(rel_path)
            if result["status"] == "created":
                created += 1
            elif result["status"] == "updated":
                updated += 1
            else:
                unchanged += 1
        except Exception as exc:
            failed_files.append({"path": rel_path, "error": str(exc)})
            skipped += 1

    for path in allowed_files:
        await ingest_path(path)

    for allowed_dir in allowed_dirs:
        if not allowed_dir.exists():
            continue
        for path in sorted(allowed_dir.rglob("*.md")):
            await ingest_path(path)

    return {
        "vault_path": str(root),
        "processed": processed,
        "created": created,
        "updated": updated,
        "unchanged": unchanged,
        "skipped": skipped,
        "ignored": ignored,
        "indexed_files": indexed_files,
        "ignored_files": ignored_files,
        "failed_files": failed_files,
    }


@asynccontextmanager
async def lifespan_db(app=None):
    await init_db_pool()
    try:
        yield
    finally:
        await close_db_pool()
