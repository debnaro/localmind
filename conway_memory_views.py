from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib import error, parse, request


DEFAULT_LOCALMIND_API_URL = "http://127.0.0.1:8765"
DEFAULT_CONWAY_OUTPUT_DIR = Path.home() / "LocalMindGenerated" / "Conway"
DEFAULT_CONWAY_LIMIT = 100
DEFAULT_STALE_DAYS = 56
DEFAULT_CATEGORIES = ("trading", "productivity", "health", "meta")
DEFAULT_SYNTHESIS_OLLAMA_URL = os.getenv("CONWAY_SYNTHESIS_OLLAMA_URL", "http://127.0.0.1:11434")
DEFAULT_SYNTHESIS_MODEL = os.getenv("CONWAY_SYNTHESIS_OLLAMA_MODEL", "").strip()
CONWAY_FALLBACK_NOTE_TYPES = {"conway_memory", "conway_briefing", "conway_reply"}
KEYWORD_RE = re.compile(r"[a-z0-9]{4,}")
EMOJI_RE = re.compile(r"[\U00010000-\U0010ffff]", flags=re.UNICODE)
STOPWORDS = {
    "that",
    "this",
    "with",
    "from",
    "have",
    "will",
    "into",
    "when",
    "what",
    "then",
    "they",
    "them",
    "over",
    "after",
    "before",
    "your",
    "their",
    "about",
    "because",
    "while",
    "still",
    "very",
    "more",
    "less",
    "todo",
    "done",
    "week",
    "weeks",
    "today",
    "daily",
    "night",
    "morning",
    "evening",
    "peto",
    "peťo",
    "alebo",
    "briefing",
    "conway",
    "ranny",
    "ranný",
    "vecerna",
    "večerná",
    "reflexia",
    "checkpoint",
    "focus",
    "hlavny",
    "hlavný",
    "dnes",
    "odpovedz",
    "sekunda",
    "sekundy",
    "kalibrovat",
    "kalibrova",
    "pomôže",
    "pomoze",
    "podla",
    "podľa",
    "inboxe",
    "zatial",
    "zatiaľ",
    "vidim",
    "vidíš",
    "prosim",
    "prosím",
    "tvoje",
    "tvoj",
    "sprav",
    "tento",
    "rann",
    "ktory",
    "ktoru",
    "ktorý",
    "ktorú",
    "veci",
    "veci",
    "tomto",
    "tomto",
    "ktora",
    "ktorá",
}
WATCHOUT_HINTS = {
    "trading": (
        "impulsiv",
        "impulsive",
        "fomo",
        "early",
        "skory",
        "skorý",
        "predčas",
        "revenge",
        "overtrade",
        "chase",
        "risk",
        "sweep",
        "distribution",
    ),
    "productivity": (
        "prokrast",
        "delay",
        "odklad",
        "chaos",
        "scatter",
        "fragment",
        "doom",
        "distraction",
        "rozptyl",
        "impulsiv",
    ),
    "health": (
        "sleep",
        "spanok",
        "spánok",
        "tired",
        "unaven",
        "weight",
        "food",
        "meal",
        "smoothie",
        "gym",
        "walk",
    ),
    "meta": (
        "drift",
        "noise",
        "chaos",
        "unclear",
        "conflict",
        "contrad",
        "scattered",
    ),
}
SENTENCE_SPLIT_RE = re.compile(r"(?<=[\.\!\?])\s+|\n+")
BOILERPLATE_LINE_HINTS = (
    "ranný conway",
    "ranny conway",
    "večerná reflexia",
    "vecerna reflexia",
    "checkpoint",
    "screen mirror",
    "odpovedz jedným slovom",
    "odpovedz jednym slovom",
    "pomôže mi to kalibrovať",
    "pomoze mi to kalibrovat",
    "podľa toho čo vidím v inboxe",
    "podla toho co vidim v inboxe",
    "čo som dnes dosiahol",
    "co som dnes dosiahol",
    "hlavný focus",
    "hlavny focus",
)
BOILERPLATE_INLINE_PATTERNS = (
    re.compile(r"^\s*[^\w\s]*\s*rann[ýy]\s+conway\b[\s—:-]*", flags=re.IGNORECASE),
    re.compile(r"^\s*[^\w\s]*\s*ve[čc]ern[áa]\s+reflexia\b[\s—:-]*", flags=re.IGNORECASE),
    re.compile(r"^\s*[^\w\s]*\s*checkpoint\b[\s—:-]*", flags=re.IGNORECASE),
    re.compile(r"^\s*[^\w\s]*\s*screen\s+mirror\b[\s—:-]*", flags=re.IGNORECASE),
    re.compile(r"\bpod[ľl]a toho [čc]o vid[ií]m v inboxe[^\\.!?]*[\\.!?]?", flags=re.IGNORECASE),
    re.compile(r"\bodpovedz jedn[ýy]m slovom alebo vetou[\\.!?]?", flags=re.IGNORECASE),
    re.compile(r"\b\(?1 sekunda, pom[oô]že mi to kalibrova[tť]\.?\)?", flags=re.IGNORECASE),
    re.compile(r"\bhlavn[ýy]\s+focus:\s*", flags=re.IGNORECASE),
)
JSON_BLOCK_RE = re.compile(r"\{.*\}", flags=re.DOTALL)
TRADING_HINTS = ("btc", "eth", "sweep", "short", "long", "trade", "trading", "setup", "distribution")
PRODUCTIVITY_HINTS = ("focus", "task", "project", "deadline", "workflow", "todo", "work", "briefing", "checkpoint")
HEALTH_HINTS = ("sleep", "weight", "smoothie", "run", "food", "meal", "health", "training", "walk", "gym")


@dataclass(frozen=True)
class ConwayMemory:
    id: str
    content: str
    source: str
    note_type: str
    tags: list[str]
    created_at: datetime
    updated_at: datetime
    category: str | None
    confidence: str | None
    supersedes: list[str]
    archived: bool
    origin_note_type: str

    @property
    def title(self) -> str:
        first_line = self.content.strip().splitlines()[0].strip() if self.content.strip() else self.id
        return first_line[:120]

    @property
    def body(self) -> str:
        lines = [line.strip() for line in self.content.strip().splitlines() if line.strip()]
        if not lines:
            return ""
        return " ".join(lines[:3])[:400]


@dataclass(frozen=True)
class ConwaySynthesisConfig:
    enabled: bool = False
    ollama_url: str = DEFAULT_SYNTHESIS_OLLAMA_URL
    model: str = DEFAULT_SYNTHESIS_MODEL


def clean_analysis_text(text: str) -> str:
    normalized = text.replace("\r\n", "\n")
    for pattern in BOILERPLATE_INLINE_PATTERNS:
        normalized = pattern.sub(" ", normalized)
    lines = [line.strip() for line in normalized.splitlines() if line.strip()]
    kept: list[str] = []
    for line in lines:
        lowered = line.lower()
        if any(hint in lowered for hint in BOILERPLATE_LINE_HINTS):
            continue
        if lowered.startswith("#"):
            lowered = lowered.lstrip("#").strip()
            if any(hint in lowered for hint in BOILERPLATE_LINE_HINTS):
                continue
            line = line.lstrip("#").strip()
        line = EMOJI_RE.sub("", line)
        line = re.sub(r"\*{1,2}", "", line).strip()
        line = re.sub(r"\s+", " ", line)
        if len(line) < 12:
            continue
        kept.append(line)
    if not kept:
        fallback = EMOJI_RE.sub("", normalized)
        fallback = re.sub(r"\*{1,2}", "", fallback)
        fallback = re.sub(r"\s+", " ", fallback).strip()
        return fallback
    return "\n".join(kept)


def http_json_request(url: str, *, method: str = "GET", payload: dict[str, Any] | None = None, timeout: int = 60) -> Any:
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = request.Request(url, headers=headers, method=method, data=data)
    with request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def discover_synthesis_model(ollama_url: str) -> str | None:
    if DEFAULT_SYNTHESIS_MODEL:
        return DEFAULT_SYNTHESIS_MODEL
    try:
        payload = http_json_request(f"{ollama_url.rstrip('/')}/api/tags", timeout=15)
    except Exception:
        return None
    models = payload.get("models", []) if isinstance(payload, dict) else []
    candidates: list[str] = []
    for model in models:
        name = str(model.get("name") or "").strip()
        lowered = name.lower()
        if not name or "embed" in lowered:
            continue
        candidates.append(name)
    if not candidates:
        return None

    def rank(name: str) -> tuple[int, str]:
        lowered = name.lower()
        if "qwen" in lowered:
            return (0, lowered)
        if "llama" in lowered:
            return (1, lowered)
        if "mistral" in lowered:
            return (2, lowered)
        if "gemma" in lowered:
            return (3, lowered)
        if "phi" in lowered:
            return (4, lowered)
        return (9, lowered)

    candidates.sort(key=rank)
    return candidates[0]


def _parse_iso_datetime(value: str) -> datetime:
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def parse_conway_memory(row: dict[str, Any]) -> ConwayMemory:
    tags = [str(tag).strip() for tag in row.get("tags", []) if str(tag).strip()]
    note_type = str(row.get("note_type") or "")
    category = next((tag.split(":", 1)[1] for tag in tags if tag.startswith("category:")), None)
    if not category:
        category = infer_category(str(row.get("content") or row.get("content_raw") or ""), tags=tags, note_type=note_type)
    confidence = next((tag.split(":", 1)[1] for tag in tags if tag.startswith("confidence:")), None)
    supersedes = [tag.split(":", 1)[1] for tag in tags if tag.startswith("supersedes:")]
    archived = "archived" in tags
    return ConwayMemory(
        id=str(row["id"]),
        content=str(row.get("content") or row.get("content_raw") or "").strip(),
        source=str(row.get("source") or ""),
        note_type=str(row.get("note_type") or ""),
        tags=tags,
        created_at=_parse_iso_datetime(str(row["created_at"])),
        updated_at=_parse_iso_datetime(str(row["updated_at"])),
        category=category,
        confidence=confidence,
        supersedes=supersedes,
        archived=archived,
        origin_note_type=note_type,
    )


def infer_category(content: str, *, tags: list[str], note_type: str) -> str:
    lowered = content.lower()
    if any(hint in lowered for hint in TRADING_HINTS):
        return "trading"
    if any(hint in lowered for hint in HEALTH_HINTS):
        return "health"
    if any(hint in lowered for hint in PRODUCTIVITY_HINTS):
        return "productivity"
    if "screen_mirror" in tags or note_type == "conway_reply":
        return "meta"
    return "meta"


def fetch_conway_memories(
    *,
    api_base_url: str,
    api_token: str,
    limit: int = DEFAULT_CONWAY_LIMIT,
) -> list[ConwayMemory]:
    query = parse.urlencode(
        {
            "limit": limit,
            "source": "mcp",
        }
    )
    req = request.Request(
        f"{api_base_url.rstrip('/')}/recent?{query}",
        headers={"X-API-Token": api_token},
        method="GET",
    )
    try:
        with request.urlopen(req, timeout=60) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"LocalMind API request failed: {exc.code} {detail}") from exc
    if not isinstance(payload, list):
        raise RuntimeError("Unexpected /recent payload for conway memories")
    filtered = []
    for row in payload:
        note_type = str(row.get("note_type") or "")
        tags = [str(tag).strip() for tag in row.get("tags", []) if str(tag).strip()]
        if note_type in CONWAY_FALLBACK_NOTE_TYPES or "conway" in tags:
            filtered.append(parse_conway_memory(row))
    return filtered


def tokenize_memory_text(text: str) -> set[str]:
    lowered = clean_analysis_text(text).lower()
    tokens = {match.group(0) for match in KEYWORD_RE.finditer(lowered)}
    return {token for token in tokens if token not in STOPWORDS}


def keyword_frequencies(memories: list[ConwayMemory]) -> dict[str, int]:
    frequencies: dict[str, int] = {}
    for memory in memories:
        for token in tokenize_memory_text(memory.content):
            frequencies[token] = frequencies.get(token, 0) + 1
    return frequencies


def top_keywords(memories: list[ConwayMemory], *, limit: int = 6) -> list[tuple[str, int]]:
    frequencies = keyword_frequencies(memories)
    ranked = sorted(frequencies.items(), key=lambda item: (-item[1], item[0]))
    return ranked[:limit]


def extract_sentences(memory: ConwayMemory) -> list[str]:
    chunks = [part.strip(" -•\t") for part in SENTENCE_SPLIT_RE.split(clean_analysis_text(memory.content)) if part.strip()]
    filtered = [chunk for chunk in chunks if len(chunk) >= 24]
    return filtered[:6]


def category_hints(category: str) -> tuple[str, ...]:
    if category == "trading":
        return TRADING_HINTS
    if category == "productivity":
        return PRODUCTIVITY_HINTS
    if category == "health":
        return HEALTH_HINTS
    return ()


def relevant_sentences_for_category(memory: ConwayMemory, category: str, *, limit: int = 2) -> list[str]:
    sentences = extract_sentences(memory)
    hints = category_hints(category)
    if not hints:
        return sentences[:limit]
    matched = [sentence for sentence in sentences if any(hint in sentence.lower() for hint in hints)]
    if matched:
        return matched[:limit]
    return sentences[:limit]


def representative_sentence_for_keyword(memories: list[ConwayMemory], keyword: str) -> tuple[ConwayMemory, str] | None:
    lowered_keyword = keyword.lower()
    for memory in sorted(memories, key=lambda item: item.updated_at, reverse=True):
        for sentence in extract_sentences(memory):
            if lowered_keyword in sentence.lower():
                return memory, sentence[:220]
    for memory in sorted(memories, key=lambda item: item.updated_at, reverse=True):
        body = memory.body or memory.title
        if lowered_keyword in body.lower():
            return memory, body[:220]
    return None


def note_type_breakdown(memories: list[ConwayMemory]) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for memory in memories:
        counts[memory.origin_note_type] = counts.get(memory.origin_note_type, 0) + 1
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))


def build_current_summary_lines(category: str, memories: list[ConwayMemory]) -> list[str]:
    active = [memory for memory in memories if not memory.archived]
    if not active:
        return ["- no active notes yet"]

    note_types = note_type_breakdown(active)
    top_type, top_type_count = note_types[0]
    keywords = top_keywords(active, limit=5)
    latest = max(memory.updated_at for memory in active)
    earliest = min(memory.created_at for memory in active)
    cadence_days = max((latest - earliest).days, 0)
    summary = [
        f"- active memory surface: `{len(active)}` notes spanning `{cadence_days}` days",
        f"- dominant source shape: `{top_type}` ({top_type_count}/{len(active)})",
        f"- latest signal refresh: `{latest.isoformat()}`",
    ]
    if keywords:
        summary.append("- dominant themes: " + ", ".join(f"`{keyword}` ({count})" for keyword, count in keywords))
    return summary


def build_recurring_pattern_lines(category: str, memories: list[ConwayMemory]) -> list[str]:
    active = [memory for memory in memories if not memory.archived]
    patterns = top_keywords(active, limit=4)
    if not patterns:
        return ["- not enough signal yet"]

    lines: list[str] = []
    for keyword, count in patterns:
        representative = representative_sentence_for_keyword(active, keyword)
        if representative:
            memory, sentence = representative
            lines.append(
                f"- `{keyword}` shows up in `{count}` notes; latest anchor `{memory.updated_at.date()}`: {sentence}"
            )
        else:
            lines.append(f"- `{keyword}` shows up in `{count}` notes")
    return lines


def build_watchout_lines(category: str, memories: list[ConwayMemory]) -> list[str]:
    hints = WATCHOUT_HINTS.get(category, ())
    active = [memory for memory in memories if not memory.archived]
    if not hints or not active:
        return ["- no obvious watchouts surfaced yet"]

    flagged: list[tuple[ConwayMemory, str]] = []
    for memory in sorted(active, key=lambda item: item.updated_at, reverse=True):
        lowered = memory.content.lower()
        if not any(hint in lowered for hint in hints):
            continue
        sentence = next((line for line in extract_sentences(memory) if any(hint in line.lower() for hint in hints)), "")
        flagged.append((memory, sentence or memory.body or memory.title))

    unique_lines: list[str] = []
    seen: set[str] = set()
    for memory, sentence in flagged:
        cleaned = sentence[:220]
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        unique_lines.append(f"- `{memory.updated_at.date()}`: {cleaned}")
        if len(unique_lines) >= 4:
            break

    return unique_lines or ["- no obvious watchouts surfaced yet"]


def build_recent_change_lines(category: str, memories: list[ConwayMemory], *, recent_days: int = 21) -> list[str]:
    active = [memory for memory in memories if not memory.archived]
    if not active:
        return ["- no recent changes yet"]

    now = datetime.now(timezone.utc)
    recent = [memory for memory in active if (now - memory.updated_at).days <= recent_days]
    older = [memory for memory in active if (now - memory.updated_at).days > recent_days]
    if not recent:
        return [f"- no updates in the last `{recent_days}` days"]

    lines = [f"- recent window: `{len(recent)}` notes in the last `{recent_days}` days"]
    recent_keywords = dict(top_keywords(recent, limit=6))
    older_keywords = dict(top_keywords(older, limit=8))
    emerging = [keyword for keyword in recent_keywords if keyword not in older_keywords]
    if emerging:
        lines.append("- emerging themes: " + ", ".join(f"`{keyword}`" for keyword in emerging[:4]))
    for memory in sorted(recent, key=lambda item: item.updated_at, reverse=True)[:3]:
        snippet = extract_sentences(memory)
        lines.append(f"- `{memory.updated_at.date()}` {(snippet[0] if snippet else memory.body or memory.title)}")
    return lines


def build_synthesis_input(category: str, memories: list[ConwayMemory]) -> str:
    active = [memory for memory in memories if not memory.archived]
    selected = sorted(active, key=lambda item: item.updated_at, reverse=True)[:8]
    blocks: list[str] = []
    for memory in selected:
        snippets = relevant_sentences_for_category(memory, category, limit=2)
        cleaned = " ".join(snippets) if snippets else clean_analysis_text(memory.content)[:220]
        blocks.append(
            "\n".join(
                [
                    f"- id: {memory.id}",
                    f"  date: {memory.updated_at.date()}",
                    f"  origin: {memory.origin_note_type}",
                    f"  tags: {', '.join(memory.tags) if memory.tags else 'none'}",
                    f"  signal: {cleaned[:320]}",
                ]
            )
        )
    return "\n".join(blocks)


def parse_synthesis_json(text: str) -> dict[str, list[str]] | None:
    match = JSON_BLOCK_RE.search(text)
    candidate = match.group(0) if match else text
    try:
        payload = json.loads(candidate)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    result: dict[str, list[str]] = {}
    for key in ("current_summary", "recurring_patterns", "watchouts", "what_changed_recently"):
        values = payload.get(key, [])
        if isinstance(values, list):
            result[key] = [str(item).strip() for item in values if str(item).strip()]
        else:
            result[key] = []
    return result


def generate_category_ai_synthesis(
    category: str,
    memories: list[ConwayMemory],
    *,
    config: ConwaySynthesisConfig,
) -> dict[str, list[str]] | None:
    if not config.enabled:
        return None
    model = config.model or discover_synthesis_model(config.ollama_url)
    if not model:
        return None

    synthesis_input = build_synthesis_input(category, memories)
    if not synthesis_input.strip():
        return None

    prompt = f"""
You are compiling a Slovak memory brief for category "{category}".
Use only the provided source notes. Do not invent facts. Prefer concrete recurring patterns over generic wording.
Return strict JSON with keys:
- current_summary
- recurring_patterns
- watchouts
- what_changed_recently
Each value must be an array of 1 to 3 short Slovak bullet strings. No markdown. No prose outside JSON.

Source notes:
{synthesis_input}
""".strip()

    try:
        payload = http_json_request(
            f"{config.ollama_url.rstrip('/')}/api/generate",
            method="POST",
            payload={
                "model": model,
                "prompt": prompt,
                "stream": False,
                "options": {"temperature": 0.2},
            },
            timeout=90,
        )
    except Exception:
        return None

    response_text = str(payload.get("response") or "").strip() if isinstance(payload, dict) else ""
    if not response_text:
        return None
    return parse_synthesis_json(response_text)


def render_section_lines(title: str, lines: list[str]) -> list[str]:
    return [f"## {title}", *(lines or ["- no signal yet"]), ""]


def keyword_overlap_score(left: ConwayMemory, right: ConwayMemory) -> float:
    left_tokens = tokenize_memory_text(left.content)
    right_tokens = tokenize_memory_text(right.content)
    if not left_tokens or not right_tokens:
        return 0.0
    overlap = left_tokens & right_tokens
    if len(overlap) < 2:
        return 0.0
    return len(overlap) / min(len(left_tokens), len(right_tokens))


def find_potential_evolution_pairs(memories: list[ConwayMemory]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    sorted_memories = sorted(memories, key=lambda item: item.created_at)
    for index, older in enumerate(sorted_memories):
        if older.archived:
            continue
        for newer in sorted_memories[index + 1 :]:
            if newer.archived:
                continue
            if older.category != newer.category:
                continue
            day_gap = (newer.created_at - older.created_at).days
            if day_gap < 7:
                continue
            score = keyword_overlap_score(older, newer)
            if score < 0.4:
                continue
            overlap_keywords = sorted(tokenize_memory_text(older.content) & tokenize_memory_text(newer.content))
            candidates.append(
                {
                    "older": older,
                    "newer": newer,
                    "score": round(score, 2),
                    "days_apart": day_gap,
                    "shared_keywords": overlap_keywords[:8],
                }
            )
    candidates.sort(key=lambda item: (-item["score"], -item["days_apart"], item["newer"].created_at))
    return candidates[:12]


def find_stale_memories(memories: list[ConwayMemory], *, stale_days: int = DEFAULT_STALE_DAYS) -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc)
    stale = []
    for memory in memories:
        if memory.archived:
            continue
        age_days = (now - memory.updated_at).days
        if age_days < stale_days:
            continue
        stale.append({"memory": memory, "age_days": age_days})
    stale.sort(key=lambda item: (-item["age_days"], item["memory"].created_at))
    return stale


def summarize_memory_stats(memories: list[ConwayMemory]) -> dict[str, Any]:
    active = [memory for memory in memories if not memory.archived]
    categories = {category: 0 for category in DEFAULT_CATEGORIES}
    uncategorized = 0
    confidence_counts = {"high": 0, "medium": 0, "other": 0}

    for memory in memories:
        if memory.category in categories:
            categories[memory.category] += 1
        else:
            uncategorized += 1
        if memory.confidence in ("high", "medium"):
            confidence_counts[memory.confidence] += 1
        else:
            confidence_counts["other"] += 1

    latest = max((memory.updated_at for memory in memories), default=None)
    return {
        "total": len(memories),
        "active": len(active),
        "archived": len(memories) - len(active),
        "categories": categories,
        "uncategorized": uncategorized,
        "confidence": confidence_counts,
        "latest_update": latest.isoformat() if latest else None,
    }


def build_index_page(memories: list[ConwayMemory], *, stale_days: int) -> str:
    stats = summarize_memory_stats(memories)
    category_lines = [
        f"- `{category}`: {count}"
        for category, count in stats["categories"].items()
        if count
    ]
    if stats["uncategorized"]:
        category_lines.append(f"- `uncategorized`: {stats['uncategorized']}")
    return "\n".join(
        [
            "# Conway Memory Views",
            "",
            "Compiled pages generated from LocalMind `conway_memory` notes.",
            "",
            "## Snapshot",
            f"- total memories: {stats['total']}",
            f"- active memories: {stats['active']}",
            f"- archived memories: {stats['archived']}",
            f"- latest update: {stats['latest_update'] or 'n/a'}",
            f"- stale threshold: {stale_days} days",
            "",
            "## Categories",
            *(category_lines or ["- no categorized memories yet"]),
            "",
            "## Pages",
            "- [Trading](Trading.md)",
            "- [Productivity](Productivity.md)",
            "- [Health](Health.md)",
            "- [Meta](Meta.md)",
            "- [Contradiction Audit](Contradiction Audit.md)",
            "- [Stale Review](Stale Review.md)",
        ]
    ).strip() + "\n"


def build_category_page(
    category: str,
    memories: list[ConwayMemory],
    *,
    synthesis: dict[str, list[str]] | None = None,
) -> str:
    scoped = [memory for memory in memories if memory.category == category]
    scoped.sort(key=lambda item: item.created_at, reverse=True)
    active = [memory for memory in scoped if not memory.archived]
    archived = [memory for memory in scoped if memory.archived]
    confidence_counts = {"high": 0, "medium": 0, "other": 0}
    for memory in scoped:
        if memory.confidence in ("high", "medium"):
            confidence_counts[memory.confidence] += 1
        else:
            confidence_counts["other"] += 1

    current_summary_lines = synthesis.get("current_summary") if synthesis else build_current_summary_lines(category, scoped)
    recurring_pattern_lines = synthesis.get("recurring_patterns") if synthesis else build_recurring_pattern_lines(category, scoped)
    watchout_lines = synthesis.get("watchouts") if synthesis else build_watchout_lines(category, scoped)
    recent_change_lines = synthesis.get("what_changed_recently") if synthesis else build_recent_change_lines(category, scoped)

    lines = [
        f"# Conway {category.title()} Memory",
        "",
        f"Compiled view for `category:{category}` memories.",
        "",
        "## Snapshot",
        f"- total: {len(scoped)}",
        f"- active: {len(active)}",
        f"- archived: {len(archived)}",
        f"- high confidence: {confidence_counts['high']}",
        f"- medium confidence: {confidence_counts['medium']}",
        "",
    ]
    if synthesis:
        lines.extend(["AI-generated synthesis over top signal notes. Timeline below stays as audit trail.", ""])
    lines.extend(render_section_lines("Current Summary", current_summary_lines))
    lines.extend(render_section_lines("Recurring Patterns", recurring_pattern_lines))
    lines.extend(render_section_lines("Watchouts", watchout_lines))
    lines.extend(render_section_lines("What Changed Recently", recent_change_lines))
    lines.extend([
        "## Active Memory Timeline",
    ])
    if active:
        for memory in active[:20]:
            lines.extend(
                [
                    f"### {memory.created_at.date()} · {memory.confidence or 'unrated'}",
                    f"- id: `{memory.id}`",
                    f"- origin note_type: `{memory.origin_note_type}`",
                    f"- updated: `{memory.updated_at.isoformat()}`",
                    f"- tags: {', '.join(f'`{tag}`' for tag in memory.tags) if memory.tags else 'none'}",
                    f"- note: {memory.body or memory.title}",
                    "",
                ]
            )
    else:
        lines.extend(["No active memories yet.", ""])

    lines.append("## Archived / Superseded")
    if archived:
        for memory in archived[:12]:
            lines.extend(
                [
                    f"- `{memory.id}` · {memory.created_at.date()} · {memory.body or memory.title}",
                ]
            )
    else:
        lines.append("- none")
    lines.append("")
    return "\n".join(lines).strip() + "\n"


def build_contradiction_audit_page(memories: list[ConwayMemory]) -> str:
    explicit_supersedes = [memory for memory in memories if memory.supersedes]
    potential_pairs = find_potential_evolution_pairs(memories)

    lines = [
        "# Conway Contradiction Audit",
        "",
        "Review-oriented artifact for conway_memory evolution. This page does not overwrite truth; it flags explicit supersedes links and same-theme memories worth checking.",
        "",
        "## Explicit Supersedes",
    ]
    if explicit_supersedes:
        for memory in sorted(explicit_supersedes, key=lambda item: item.created_at, reverse=True):
            supersedes = ", ".join(f"`{note_id}`" for note_id in memory.supersedes)
            lines.extend(
                [
                    f"- `{memory.id}` ({memory.category or 'uncategorized'}) supersedes {supersedes}",
                    f"  - {memory.body or memory.title}",
                ]
            )
    else:
        lines.append("- none")

    lines.extend(["", "## Potential Same-Theme Evolution Candidates"])
    if potential_pairs:
        for item in potential_pairs:
            older: ConwayMemory = item["older"]
            newer: ConwayMemory = item["newer"]
            lines.extend(
                [
                    f"- `{older.id}` -> `{newer.id}` · `{older.category or 'uncategorized'}` · overlap `{item['score']}` · {item['days_apart']} days apart",
                    f"  - shared keywords: {', '.join(item['shared_keywords']) if item['shared_keywords'] else 'n/a'}",
                    f"  - older ({older.origin_note_type}): {older.body or older.title}",
                    f"  - newer ({newer.origin_note_type}): {newer.body or newer.title}",
                ]
            )
    else:
        lines.append("- none")

    lines.append("")
    return "\n".join(lines).strip() + "\n"


def build_stale_review_page(memories: list[ConwayMemory], *, stale_days: int) -> str:
    stale = find_stale_memories(memories, stale_days=stale_days)
    lines = [
        "# Conway Stale Memory Review",
        "",
        f"Active conway_memory notes older than `{stale_days}` days. Use this as a review queue, not as auto-delete input.",
        "",
        "## Review Queue",
    ]
    if stale:
        for item in stale:
            memory: ConwayMemory = item["memory"]
            lines.extend(
                [
                    f"- `{memory.id}` · `{memory.category or 'uncategorized'}` · {item['age_days']} days old · confidence `{memory.confidence or 'unrated'}`",
                    f"  - origin note_type: `{memory.origin_note_type}`",
                    f"  - updated: `{memory.updated_at.isoformat()}`",
                    f"  - note: {memory.body or memory.title}",
                ]
            )
    else:
        lines.append("- no stale active memories")
    lines.append("")
    return "\n".join(lines).strip() + "\n"


def build_conway_memory_views(
    memories: list[ConwayMemory],
    *,
    stale_days: int = DEFAULT_STALE_DAYS,
    synthesis_config: ConwaySynthesisConfig | None = None,
) -> dict[str, str]:
    synthesis_config = synthesis_config or ConwaySynthesisConfig()
    category_syntheses = {
        category: generate_category_ai_synthesis(category, [memory for memory in memories if memory.category == category], config=synthesis_config)
        for category in DEFAULT_CATEGORIES
    }
    pages = {
        "_Index.md": build_index_page(memories, stale_days=stale_days),
        "Trading.md": build_category_page("trading", memories, synthesis=category_syntheses["trading"]),
        "Productivity.md": build_category_page("productivity", memories, synthesis=category_syntheses["productivity"]),
        "Health.md": build_category_page("health", memories, synthesis=category_syntheses["health"]),
        "Meta.md": build_category_page("meta", memories, synthesis=category_syntheses["meta"]),
        "Contradiction Audit.md": build_contradiction_audit_page(memories),
        "Stale Review.md": build_stale_review_page(memories, stale_days=stale_days),
    }
    return pages


def write_conway_memory_views(output_dir: Path, pages: dict[str, str]) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, content in pages.items():
        path = output_dir / name
        path.write_text(content, encoding="utf-8")
        written.append(path)
    return written


def generate_conway_memory_views(
    *,
    api_base_url: str,
    api_token: str,
    output_dir: Path,
    limit: int = DEFAULT_CONWAY_LIMIT,
    stale_days: int = DEFAULT_STALE_DAYS,
    dry_run: bool = False,
    enable_ai_synthesis: bool = False,
    synthesis_ollama_url: str = DEFAULT_SYNTHESIS_OLLAMA_URL,
    synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
) -> dict[str, Any]:
    memories = fetch_conway_memories(api_base_url=api_base_url, api_token=api_token, limit=limit)
    synthesis_config = ConwaySynthesisConfig(
        enabled=enable_ai_synthesis,
        ollama_url=synthesis_ollama_url,
        model=synthesis_model,
    )
    pages = build_conway_memory_views(memories, stale_days=stale_days, synthesis_config=synthesis_config)
    written_paths: list[str] = []
    if not dry_run:
        written = write_conway_memory_views(output_dir, pages)
        written_paths = [str(path) for path in written]

    stats = summarize_memory_stats(memories)
    contradiction_candidates = find_potential_evolution_pairs(memories)
    stale = find_stale_memories(memories, stale_days=stale_days)
    return {
        "memories": len(memories),
        "active": stats["active"],
        "archived": stats["archived"],
        "latest_update": stats["latest_update"],
        "output_dir": str(output_dir),
        "pages": sorted(pages.keys()),
        "written_files": written_paths,
        "potential_evolution_candidates": len(contradiction_candidates),
        "stale_review_count": len(stale),
        "category_counts": stats["categories"],
        "ai_synthesis_enabled": enable_ai_synthesis,
        "ai_synthesis_model": synthesis_config.model or discover_synthesis_model(synthesis_config.ollama_url),
    }


def to_pretty_json(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)
