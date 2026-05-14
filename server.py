from datetime import datetime
from typing import Any, Literal, Optional
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from core import (
    SETTINGS,
    actor_name,
    brain_prime,
    compact_notes,
    compaction_backlog,
    capture_note,
    claim_task,
    close_task,
    create_task,
    embedding_backlog,
    get_brain_state,
    get_note,
    get_task,
    lifespan_db,
    link_notes,
    link_task_note,
    link_tasks,
    list_note_links,
    list_target_note_links,
    list_tasks,
    recent_notes,
    ready_tasks,
    retry_missing_embeddings,
    run_default_compaction,
    search_notes,
    set_actor,
    reset_actor,
    source_quality_report,
    sync_obsidian_notes,
    update_note_promotion,
    update_note_tags,
    update_brain_state,
    update_task_status,
    utc_now_iso,
)


class CaptureRequest(BaseModel):
    content: str = Field(min_length=1)
    note_type: str = "thought"
    source: Literal["manual", "telegram", "mcp", "ios_shortcut", "omi"] = "manual"
    source_ref: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    sensitivity: Literal["S0", "S1", "S2"] = "S0"
    is_read_only: bool = False
    external_updated_at: Optional[datetime] = None


class FocusUpdate(BaseModel):
    current: str
    projects: list[str] = Field(default_factory=list)


class GoalsUpdate(BaseModel):
    long_term: list[str] = Field(default_factory=list)
    mid_term: list[str] = Field(default_factory=list)
    short_term: list[str] = Field(default_factory=list)


class NoteTagsPatchRequest(BaseModel):
    add_tags: list[str] = Field(default_factory=list)
    remove_tags: list[str] = Field(default_factory=list)


class NotePromotionRequest(BaseModel):
    status: Literal["promoted", "needs_review", "archived", "neutral"]
    reason: Optional[str] = None


class TaskCreateRequest(BaseModel):
    title: str = Field(min_length=1)
    project: str = ""
    description: str = ""
    priority: int = Field(default=3, ge=1, le=5)
    status: Literal["open", "in_progress", "blocked", "done", "canceled"] = "open"
    assignee: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    blocked_by: list[str] = Field(default_factory=list)


class TaskStatusRequest(BaseModel):
    status: Literal["open", "in_progress", "blocked", "done", "canceled"]
    assignee: Optional[str] = None
    completion_note: Optional[str] = None


class TaskClaimRequest(BaseModel):
    assignee: str = "agent"


class TaskCloseRequest(BaseModel):
    completion_note: Optional[str] = None


class TaskLinkRequest(BaseModel):
    to_task_id: str
    link_type: Literal["blocked_by", "relates_to", "duplicates", "supersedes", "parent_of"] = "relates_to"


class TaskNoteLinkRequest(BaseModel):
    note_id: str
    link_type: Literal["relates_to", "evidence", "decision", "source", "context"] = "relates_to"


class NoteLinkRequest(BaseModel):
    to_note_id: Optional[str] = None
    target_type: Literal["note", "project", "decision", "source", "url", "external"] = "note"
    target_ref: Optional[str] = None
    link_type: Literal[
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
    ] = "relates_to"
    strength: float = Field(default=1.0, ge=0.0, le=1.0)
    reason: Optional[str] = None


async def require_token(
    x_api_token: Optional[str] = Header(default=None),
    x_client_name: Optional[str] = Header(default=None),
) -> dict[str, str]:
    if not SETTINGS.brain_api_token:
        raise HTTPException(status_code=500, detail="Server not configured for auth")
    if x_api_token != SETTINGS.brain_api_token:
        raise HTTPException(status_code=401, detail="Invalid API token")
    return {"client_name": x_client_name or "localmind-api"}


app = FastAPI(title="LocalMind API", version="2.0.0", lifespan=lifespan_db)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost",
        "http://127.0.0.1",
    ],
    allow_methods=["GET", "POST", "PUT", "PATCH"],
    allow_headers=["*"],
)


@app.get("/health")
async def health():
    return {"status": "ok", "time": utc_now_iso(), "actor": actor_name("public")}


@app.get("/api/status")
async def api_status():
    return await health()


@app.post("/capture")
async def capture(req: CaptureRequest, auth: dict[str, str] = Depends(require_token)):
    tokens = set_actor(auth["client_name"], req.source)
    try:
        result = await capture_note(
            content=req.content,
            note_type=req.note_type,
            source=req.source,
            source_ref=req.source_ref,
            tags=req.tags,
            metadata=req.metadata,
            sensitivity=req.sensitivity,
            is_read_only=req.is_read_only,
            external_updated_at=req.external_updated_at,
            ingest_status="captured" if req.source != "obsidian" else "synced",
        )
    finally:
        reset_actor(tokens)
    return {
        **result,
        "note_type": req.note_type,
        "source": req.source,
        "tags": req.tags,
    }


@app.get("/search")
async def search(
    q: str = Query(..., min_length=1),
    limit: int = Query(5, ge=1, le=20),
    note_type: Optional[str] = None,
    source: Optional[str] = None,
    tag: Optional[str] = None,
    auth: dict[str, str] = Depends(require_token),
):
    tokens = set_actor(auth["client_name"], "search")
    try:
        return await search_notes(q, limit=limit, note_type=note_type, source=source, tag=tag)
    finally:
        reset_actor(tokens)


@app.get("/recent")
async def recent(
    limit: int = Query(20, ge=1, le=100),
    source: Optional[str] = None,
    note_type: Optional[str] = None,
    tag: Optional[str] = None,
    auth: dict[str, str] = Depends(require_token),
):
    tokens = set_actor(auth["client_name"], "recent")
    try:
        return await recent_notes(limit=limit, source=source, note_type=note_type, tag=tag)
    finally:
        reset_actor(tokens)


@app.get("/notes/{note_id}")
async def note_detail(note_id: UUID, auth: dict[str, str] = Depends(require_token)):
    tokens = set_actor(auth["client_name"], "note-detail")
    try:
        note = await get_note(str(note_id))
    finally:
        reset_actor(tokens)
    if not note:
        raise HTTPException(status_code=404, detail="Note not found")
    return note


@app.patch("/notes/{note_id}")
async def patch_note_tags(
    note_id: UUID,
    req: NoteTagsPatchRequest,
    auth: dict[str, str] = Depends(require_token),
):
    tokens = set_actor(auth["client_name"], "note-patch")
    try:
        try:
            note = await update_note_tags(
                str(note_id),
                add_tags=req.add_tags,
                remove_tags=req.remove_tags,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        reset_actor(tokens)
    if not note:
        raise HTTPException(status_code=404, detail="Note not found")
    return note


@app.post("/notes/{note_id}/promotion")
async def note_promotion(
    note_id: UUID,
    req: NotePromotionRequest,
    auth: dict[str, str] = Depends(require_token),
):
    tokens = set_actor(auth["client_name"], "note-promotion")
    try:
        try:
            note = await update_note_promotion(
                str(note_id),
                status=req.status,
                reason=req.reason,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        reset_actor(tokens)
    if not note:
        raise HTTPException(status_code=404, detail="Note not found")
    return note


@app.post("/notes/{note_id}/links")
async def note_link_create(note_id: UUID, req: NoteLinkRequest, auth: dict[str, str] = Depends(require_token)):
    tokens = set_actor(auth["client_name"], "note-link")
    try:
        try:
            return await link_notes(
                str(note_id),
                to_note_id=req.to_note_id,
                link_type=req.link_type,
                target_type=req.target_type,
                target_ref=req.target_ref,
                strength=req.strength,
                reason=req.reason,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        reset_actor(tokens)


@app.get("/notes/{note_id}/links")
async def note_link_list(
    note_id: UUID,
    direction: Literal["outgoing", "incoming", "both"] = "both",
    link_type: Optional[
        Literal[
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
        ]
    ] = None,
    limit: int = Query(50, ge=1, le=200),
    auth: dict[str, str] = Depends(require_token),
):
    tokens = set_actor(auth["client_name"], "note-link")
    try:
        try:
            return await list_note_links(str(note_id), direction=direction, link_type=link_type, limit=limit)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        reset_actor(tokens)


@app.get("/notes/{note_id}/backlinks")
async def note_backlinks(
    note_id: UUID,
    link_type: Optional[
        Literal[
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
        ]
    ] = None,
    limit: int = Query(50, ge=1, le=200),
    auth: dict[str, str] = Depends(require_token),
):
    tokens = set_actor(auth["client_name"], "note-link")
    try:
        try:
            return await list_note_links(str(note_id), direction="incoming", link_type=link_type, limit=limit)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        reset_actor(tokens)


@app.get("/links/target")
async def target_note_links(
    target_type: Literal["project", "decision", "source", "url", "external"],
    target_ref: str = Query(..., min_length=1),
    link_type: Optional[
        Literal[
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
        ]
    ] = None,
    limit: int = Query(50, ge=1, le=200),
    auth: dict[str, str] = Depends(require_token),
):
    tokens = set_actor(auth["client_name"], "note-link")
    try:
        try:
            return await list_target_note_links(target_type=target_type, target_ref=target_ref, link_type=link_type, limit=limit)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        reset_actor(tokens)


@app.post("/ingest/obsidian/sync")
async def obsidian_sync(auth: dict[str, str] = Depends(require_token)):
    tokens = set_actor(auth["client_name"], "obsidian")
    try:
        return await sync_obsidian_notes()
    finally:
        reset_actor(tokens)


@app.get("/maintenance/embeddings/backlog")
async def maintenance_embedding_backlog(
    source: Optional[str] = None,
    auth: dict[str, str] = Depends(require_token),
):
    tokens = set_actor(auth["client_name"], "maintenance")
    try:
        return await embedding_backlog(source=source)
    finally:
        reset_actor(tokens)


@app.post("/maintenance/embeddings/retry")
async def maintenance_embedding_retry(
    limit: int = Query(25, ge=1, le=200),
    source: Optional[str] = None,
    auth: dict[str, str] = Depends(require_token),
):
    tokens = set_actor(auth["client_name"], "maintenance")
    try:
        return await retry_missing_embeddings(limit=limit, source=source)
    finally:
        reset_actor(tokens)


@app.get("/maintenance/compaction/backlog")
async def maintenance_compaction_backlog(
    older_than_days: int = Query(60, ge=1, le=3650),
    source: Optional[Literal["manual", "telegram", "mcp", "ios_shortcut", "omi", "obsidian"]] = None,
    note_type: Optional[str] = None,
    auth: dict[str, str] = Depends(require_token),
):
    tokens = set_actor(auth["client_name"], "compaction")
    try:
        try:
            return await compaction_backlog(older_than_days=older_than_days, source=source, note_type=note_type)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        reset_actor(tokens)


@app.post("/maintenance/compaction/run")
async def maintenance_compaction_run(
    source: Optional[Literal["manual", "telegram", "mcp", "ios_shortcut", "omi", "obsidian"]] = None,
    note_type: Optional[str] = None,
    older_than_days: int = Query(60, ge=1, le=3650),
    limit: int = Query(100, ge=1, le=500),
    auth: dict[str, str] = Depends(require_token),
):
    tokens = set_actor(auth["client_name"], "compaction")
    try:
        try:
            if source:
                return await compact_notes(source=source, note_type=note_type, older_than_days=older_than_days, limit=limit)
            return await run_default_compaction()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        reset_actor(tokens)


@app.get("/reports/source-quality")
async def report_source_quality(
    days: int = Query(7, ge=1, le=365),
    auth: dict[str, str] = Depends(require_token),
):
    tokens = set_actor(auth["client_name"], "report")
    try:
        return await source_quality_report(days=days)
    finally:
        reset_actor(tokens)


@app.post("/tasks")
async def task_create(req: TaskCreateRequest, auth: dict[str, str] = Depends(require_token)):
    tokens = set_actor(auth["client_name"], "task")
    try:
        try:
            return await create_task(
                title=req.title,
                project=req.project,
                description=req.description,
                priority=req.priority,
                status=req.status,
                assignee=req.assignee,
                tags=req.tags,
                metadata=req.metadata,
                blocked_by=req.blocked_by,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        reset_actor(tokens)


@app.get("/tasks")
async def task_list(
    project: Optional[str] = None,
    status: Optional[Literal["open", "in_progress", "blocked", "done", "canceled"]] = None,
    assignee: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    auth: dict[str, str] = Depends(require_token),
):
    tokens = set_actor(auth["client_name"], "task")
    try:
        return await list_tasks(project=project, status=status, assignee=assignee, limit=limit)
    finally:
        reset_actor(tokens)


@app.get("/tasks/ready")
async def task_ready(
    project: Optional[str] = None,
    limit: int = Query(20, ge=1, le=100),
    auth: dict[str, str] = Depends(require_token),
):
    tokens = set_actor(auth["client_name"], "task")
    try:
        return await ready_tasks(project=project, limit=limit)
    finally:
        reset_actor(tokens)


@app.get("/tasks/{task_id}")
async def task_detail(task_id: UUID, auth: dict[str, str] = Depends(require_token)):
    tokens = set_actor(auth["client_name"], "task")
    try:
        task = await get_task(str(task_id))
    finally:
        reset_actor(tokens)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@app.post("/tasks/{task_id}/status")
async def task_status_update(task_id: UUID, req: TaskStatusRequest, auth: dict[str, str] = Depends(require_token)):
    tokens = set_actor(auth["client_name"], "task")
    try:
        task = await update_task_status(
            str(task_id),
            status=req.status,
            assignee=req.assignee,
            completion_note=req.completion_note,
        )
    finally:
        reset_actor(tokens)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@app.post("/tasks/{task_id}/claim")
async def task_claim(task_id: UUID, req: TaskClaimRequest, auth: dict[str, str] = Depends(require_token)):
    tokens = set_actor(auth["client_name"], "task")
    try:
        task = await claim_task(str(task_id), assignee=req.assignee)
    finally:
        reset_actor(tokens)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@app.post("/tasks/{task_id}/close")
async def task_close(task_id: UUID, req: TaskCloseRequest, auth: dict[str, str] = Depends(require_token)):
    tokens = set_actor(auth["client_name"], "task")
    try:
        task = await close_task(str(task_id), completion_note=req.completion_note)
    finally:
        reset_actor(tokens)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@app.post("/tasks/{task_id}/links")
async def task_link(task_id: UUID, req: TaskLinkRequest, auth: dict[str, str] = Depends(require_token)):
    tokens = set_actor(auth["client_name"], "task")
    try:
        try:
            return await link_tasks(str(task_id), req.to_task_id, link_type=req.link_type)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        reset_actor(tokens)


@app.post("/tasks/{task_id}/notes")
async def task_note_link(task_id: UUID, req: TaskNoteLinkRequest, auth: dict[str, str] = Depends(require_token)):
    tokens = set_actor(auth["client_name"], "task")
    try:
        try:
            return await link_task_note(str(task_id), req.note_id, link_type=req.link_type)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        reset_actor(tokens)


@app.get("/prime")
async def prime(
    project: Optional[str] = None,
    query: Optional[str] = None,
    limit: int = Query(5, ge=1, le=20),
    auth: dict[str, str] = Depends(require_token),
):
    tokens = set_actor(auth["client_name"], "prime")
    try:
        return await brain_prime(project=project, query=query, limit=limit)
    finally:
        reset_actor(tokens)


@app.get("/brain/focus")
async def get_focus(auth: dict[str, str] = Depends(require_token)):
    tokens = set_actor(auth["client_name"], "brain-state")
    try:
        return await get_brain_state("focus")
    finally:
        reset_actor(tokens)


@app.put("/brain/focus")
async def update_focus(req: FocusUpdate, auth: dict[str, str] = Depends(require_token)):
    tokens = set_actor(auth["client_name"], "brain-state")
    try:
        return await update_brain_state(
            "focus",
            {
                "current": req.current,
                "projects": req.projects,
                "updated": utc_now_iso(),
            },
        )
    finally:
        reset_actor(tokens)


@app.get("/brain/goals")
async def get_goals(auth: dict[str, str] = Depends(require_token)):
    tokens = set_actor(auth["client_name"], "brain-state")
    try:
        return await get_brain_state("goals")
    finally:
        reset_actor(tokens)


@app.put("/brain/goals")
async def update_goals(req: GoalsUpdate, auth: dict[str, str] = Depends(require_token)):
    tokens = set_actor(auth["client_name"], "brain-state")
    try:
        return await update_brain_state(
            "goals",
            {
                "long_term": req.long_term,
                "mid_term": req.mid_term,
                "short_term": req.short_term,
                "updated": utc_now_iso(),
            },
        )
    finally:
        reset_actor(tokens)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("server:app", host="0.0.0.0", port=SETTINGS.port, reload=False)
