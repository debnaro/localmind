import contextlib
from collections.abc import AsyncIterator
from contextvars import Token

from mcp.server.fastmcp import FastMCP
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount

from core import (
    SETTINGS,
    brain_prime as brain_prime_core,
    compact_notes,
    compaction_backlog,
    capture_note,
    claim_task,
    close_db_pool,
    close_task,
    create_task,
    format_conway_memory_atom,
    format_decision_note,
    get_brain_state,
    get_note,
    init_db_pool,
    link_notes,
    link_task_note,
    link_tasks,
    list_note_links,
    list_target_note_links,
    recent_notes,
    ready_tasks,
    reset_actor,
    run_default_compaction,
    search_notes,
    set_actor,
    source_quality_report,
    update_note_promotion,
)


class MCPAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        client_name = None
        token_value = None
        auth_header = request.headers.get("authorization", "")
        if auth_header.startswith("Bearer "):
            token_value = auth_header.split(" ", 1)[1].strip()
        else:
            token_value = request.headers.get("x-api-token")

        for name, candidate in SETTINGS.mcp_client_tokens.items():
            if token_value and candidate == token_value:
                client_name = name
                break

        if not client_name:
            return JSONResponse({"error": "Unauthorized MCP client"}, status_code=401)

        tokens = set_actor(client_name, "mcp")
        try:
            return await call_next(request)
        finally:
            reset_actor(tokens)


@contextlib.asynccontextmanager
async def app_lifespan(app: Starlette) -> AsyncIterator[None]:
    await init_db_pool()
    async with mcp.session_manager.run():
        yield
    await close_db_pool()


mcp = FastMCP(
    "LocalMind",
    instructions="Read and append notes to LocalMind. Updates are append-only in this version.",
    stateless_http=True,
    json_response=True,
)


SNIPPET_LENGTH = 500
MIN_SNIPPET_LENGTH = 50
MAX_SNIPPET_LENGTH = 2000


def _truncate_content(results: list[dict], length: int = SNIPPET_LENGTH) -> list[dict]:
    length = max(MIN_SNIPPET_LENGTH, min(length, MAX_SNIPPET_LENGTH))
    for r in results:
        if len(r.get("content", "")) > length:
            r["content"] = r["content"][:length] + "…"
    return results


@mcp.tool()
async def brain_search(
    query: str,
    limit: int = 5,
    note_type: str | None = None,
    source: str | None = None,
    snippet_length: int = SNIPPET_LENGTH,
) -> list[dict]:
    """Search notes by semantic similarity.

    Returns snippets only. Use `snippet_length` for a slightly longer preview when needed,
    and call `brain_get_note` with the note ID when full content is required.
    """
    return _truncate_content(
        await search_notes(query, limit=limit, note_type=note_type, source=source),
        length=snippet_length,
    )


@mcp.tool()
async def brain_recent(limit: int = 10, source: str | None = None, snippet_length: int = SNIPPET_LENGTH) -> list[dict]:
    """List recently captured notes.

    Returns snippets only. Use `snippet_length` for a slightly longer preview when needed,
    and call `brain_get_note` with the note ID when full content is required.
    """
    return _truncate_content(await recent_notes(limit=limit, source=source), length=snippet_length)


@mcp.tool()
async def brain_get_note(note_id: str) -> dict:
    note = await get_note(note_id)
    if not note:
        return {"error": "Note not found", "note_id": note_id}
    return note


@mcp.tool()
async def brain_capture(
    content: str,
    note_type: str = "thought",
    source: str = "mcp",
    tags: list[str] | None = None,
    sensitivity: str = "S0",
) -> dict:
    if source != "mcp":
        source = "mcp"
    return await capture_note(
        content=content,
        note_type=note_type,
        source=source,
        tags=tags or [],
        sensitivity=sensitivity,
        metadata={"capture_via": "mcp"},
        ingest_status="captured",
    )


@mcp.tool()
async def brain_capture_decision(
    title: str,
    context: str,
    decision: str,
    why: str,
    next_step: str,
    tags: list[str] | None = None,
    sensitivity: str = "S0",
) -> dict:
    content = format_decision_note(
        title=title,
        context=context,
        decision=decision,
        why=why,
        next_step=next_step,
    )
    merged_tags = list(dict.fromkeys(["decision", *(tags or [])]))
    return await capture_note(
        content=content,
        note_type="decision",
        source="mcp",
        tags=merged_tags,
        sensitivity=sensitivity,
        metadata={"capture_via": "mcp", "capture_type": "decision"},
        ingest_status="captured",
    )


@mcp.tool()
async def brain_capture_conway_memory(
    content: str,
    category: str,
    confidence: str = "medium",
    evidence: str | None = None,
    supersedes: list[str] | None = None,
    tags: list[str] | None = None,
    sensitivity: str = "S0",
) -> dict:
    """Capture one atomic Conway long-term memory.

    Use this for durable patterns or facts, not for whole briefings.
    """
    formatted = format_conway_memory_atom(
        content=content,
        category=category,
        confidence=confidence,
        evidence=evidence,
    )
    merged_tags = [
        "conway",
        "memory",
        f"category:{category.strip().lower()}",
        f"confidence:{confidence.strip().lower()}",
        *(f"supersedes:{note_id}" for note_id in (supersedes or [])),
        *(tags or []),
    ]
    merged_tags = list(dict.fromkeys(merged_tags))
    return await capture_note(
        content=formatted,
        note_type="conway_memory",
        source="mcp",
        tags=merged_tags,
        sensitivity=sensitivity,
        metadata={
            "capture_via": "mcp",
            "capture_type": "conway_memory_atom",
            "category": category.strip().lower(),
            "confidence": confidence.strip().lower(),
            "evidence": evidence,
            "supersedes": supersedes or [],
        },
        ingest_status="captured",
    )


@mcp.tool()
async def brain_update_note_promotion(
    note_id: str,
    status: str,
    reason: str | None = None,
) -> dict:
    """Mark a note as promoted, needs_review, archived, or neutral."""
    note = await update_note_promotion(note_id, status=status, reason=reason)
    if not note:
        return {"error": "Note not found", "note_id": note_id}
    return note


@mcp.tool()
async def brain_source_quality(days: int = 7) -> dict:
    """Summarize LocalMind source quality and recent ingest health."""
    return await source_quality_report(days=days)


@mcp.tool()
async def brain_compaction_backlog(
    older_than_days: int = 60,
    source: str | None = None,
    note_type: str | None = None,
) -> dict:
    """Show old low-level notes that can be compacted into memory digests."""
    try:
        return await compaction_backlog(older_than_days=older_than_days, source=source, note_type=note_type)
    except ValueError as exc:
        return {"error": str(exc)}


@mcp.tool()
async def brain_compact_notes(
    source: str,
    note_type: str | None = None,
    older_than_days: int = 60,
    limit: int = 100,
) -> dict:
    """Create a memory_digest note from old low-level notes and tag raw notes as compacted."""
    try:
        return await compact_notes(source=source, note_type=note_type, older_than_days=older_than_days, limit=limit)
    except ValueError as exc:
        return {"error": str(exc)}


@mcp.tool()
async def brain_run_default_compaction() -> dict:
    """Run the safe default compaction policies for Telegram, Omi, and YouTube summary noise."""
    return await run_default_compaction()


@mcp.tool()
async def brain_task_create(
    title: str,
    project: str = "",
    description: str = "",
    priority: int = 3,
    tags: list[str] | None = None,
    blocked_by: list[str] | None = None,
) -> dict:
    """Create a lightweight LocalMind task for agent work coordination."""
    return await create_task(
        title=title,
        project=project,
        description=description,
        priority=priority,
        tags=tags or [],
        metadata={"capture_via": "mcp"},
        blocked_by=blocked_by or [],
    )


@mcp.tool()
async def brain_task_ready(project: str | None = None, limit: int = 10) -> list[dict]:
    """List open tasks that are not blocked by unfinished dependencies."""
    return await ready_tasks(project=project, limit=limit)


@mcp.tool()
async def brain_task_claim(task_id: str, assignee: str = "agent") -> dict:
    """Mark a task as in progress and assign it."""
    task = await claim_task(task_id, assignee=assignee)
    if not task:
        return {"error": "Task not found", "task_id": task_id}
    return task


@mcp.tool()
async def brain_task_close(task_id: str, completion_note: str | None = None) -> dict:
    """Close a task as done."""
    task = await close_task(task_id, completion_note=completion_note)
    if not task:
        return {"error": "Task not found", "task_id": task_id}
    return task


@mcp.tool()
async def brain_task_link(
    from_task_id: str,
    to_task_id: str,
    link_type: str = "relates_to",
) -> dict:
    """Link two tasks with relates_to, blocked_by, duplicates, supersedes, or parent_of."""
    return await link_tasks(from_task_id, to_task_id, link_type=link_type)


@mcp.tool()
async def brain_task_link_note(
    task_id: str,
    note_id: str,
    link_type: str = "relates_to",
) -> dict:
    """Attach a Brain note to a task as context, evidence, decision, source, or relates_to."""
    return await link_task_note(task_id, note_id, link_type=link_type)


@mcp.tool()
async def brain_note_link(
    from_note_id: str,
    to_note_id: str | None = None,
    link_type: str = "relates_to",
    target_type: str = "note",
    target_ref: str | None = None,
    strength: float = 1.0,
    reason: str | None = None,
) -> dict:
    """Link a Brain note to another note or an external target like a project.

    link_type supports relates_to, duplicates, supersedes, contradicts, supports,
    replies_to, evidence, decision, source, and context.
    """
    try:
        return await link_notes(
            from_note_id,
            to_note_id=to_note_id,
            link_type=link_type,
            target_type=target_type,
            target_ref=target_ref,
            strength=strength,
            reason=reason,
        )
    except ValueError as exc:
        return {"error": str(exc)}


@mcp.tool()
async def brain_note_links(
    note_id: str,
    direction: str = "both",
    link_type: str | None = None,
    limit: int = 50,
) -> list[dict] | dict:
    """List note graph links for a note. direction: outgoing, incoming, or both."""
    try:
        return await list_note_links(note_id, direction=direction, link_type=link_type, limit=limit)
    except ValueError as exc:
        return {"error": str(exc)}


@mcp.tool()
async def brain_note_backlinks(
    note_id: str,
    link_type: str | None = None,
    limit: int = 50,
) -> list[dict] | dict:
    """List incoming note graph links for a note."""
    try:
        return await list_note_links(note_id, direction="incoming", link_type=link_type, limit=limit)
    except ValueError as exc:
        return {"error": str(exc)}


@mcp.tool()
async def brain_target_links(
    target_type: str,
    target_ref: str,
    link_type: str | None = None,
    limit: int = 50,
) -> list[dict] | dict:
    """List notes linked to an external target such as target_type='project'."""
    try:
        return await list_target_note_links(target_type=target_type, target_ref=target_ref, link_type=link_type, limit=limit)
    except ValueError as exc:
        return {"error": str(exc)}


@mcp.tool()
async def brain_prime(project: str | None = None, query: str | None = None, limit: int = 5) -> dict:
    """Return a compact project briefing for starting a new agent thread."""
    return await brain_prime_core(project=project, query=query, limit=limit)


@mcp.tool()
async def brain_get_focus() -> dict:
    return await get_brain_state("focus")


@mcp.tool()
async def brain_get_goals() -> dict:
    return await get_brain_state("goals")


app = Starlette(
    routes=[Mount("/", app=mcp.streamable_http_app())],
    lifespan=app_lifespan,
)
app.add_middleware(MCPAuthMiddleware)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("mcp_server:app", host="0.0.0.0", port=SETTINGS.mcp_port, reload=False)
