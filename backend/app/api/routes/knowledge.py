from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import WRITE_ROLES, get_current_user, resolve_workspace_context
from app.core.database import get_db
from app.core.exceptions import ProviderConfigurationError, ProviderResponseError
from app.models.workspace import User
from app.schemas.knowledge import (
    KnowledgeDocumentCreate,
    KnowledgeDocumentRead,
    KnowledgeSearchRequest,
    KnowledgeSearchResponse,
    KnowledgeStats,
    TaskKnowledgeSnapshotList,
    TaskKnowledgeSnapshotRead,
)
from app.schemas.workspace import WorkspaceContext
from app.services.knowledge import KnowledgeService
from app.services.task_knowledge import TaskKnowledgeService

router = APIRouter(dependencies=[Depends(get_current_user)])


def provider_error(exc: Exception) -> HTTPException:
    return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))


def _context(
    session: Session,
    user: User,
    workspace_id: str | None,
    *,
    write: bool,
) -> WorkspaceContext:
    allowed = WRITE_ROLES if write else {"owner", "editor", "viewer"}
    return resolve_workspace_context(session, user, workspace_id, allowed)


@router.post(
    "/documents",
    response_model=KnowledgeDocumentRead,
    status_code=status.HTTP_201_CREATED,
)
def ingest_document(
    document: KnowledgeDocumentCreate,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    workspace_id: str | None = Query(default=None),
) -> KnowledgeDocumentRead:
    context = _context(session, user, workspace_id, write=True)
    try:
        result = KnowledgeService(session, workspace_id=context.workspace_id).ingest(document)
    except (ProviderConfigurationError, ProviderResponseError) as exc:
        raise provider_error(exc) from exc
    return KnowledgeDocumentRead.model_validate(result)


@router.post("/search", response_model=KnowledgeSearchResponse)
def search_knowledge(
    request: KnowledgeSearchRequest,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    workspace_id: str | None = Query(default=None),
) -> KnowledgeSearchResponse:
    context = _context(session, user, workspace_id, write=False)
    try:
        service = KnowledgeService(session, workspace_id=context.workspace_id)
        hits = service.search(request.query, request.top_k)
    except (ProviderConfigurationError, ProviderResponseError) as exc:
        raise provider_error(exc) from exc
    return KnowledgeSearchResponse(
        query=request.query,
        embedding_model=service.embedding_service.model_name,
        hits=hits,
    )


def _task_in_workspace(session: Session, task_id: str, workspace_id: str):
    from app.repositories.task_repository import TaskRepository

    task = TaskRepository(session).get(task_id)
    if task is None or task.workspace_id != workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return task


@router.get("/tasks", response_model=list[TaskKnowledgeSnapshotRead])
def list_task_knowledge_snapshots(
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    workspace_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[TaskKnowledgeSnapshotRead]:
    context = _context(session, user, workspace_id, write=False)
    snapshots = TaskKnowledgeService(session).list_recent(
        workspace_id=context.workspace_id, limit=limit
    )
    return [TaskKnowledgeSnapshotRead.model_validate(item) for item in snapshots]


@router.get("/tasks/{task_id}", response_model=TaskKnowledgeSnapshotRead)
def get_task_knowledge_snapshot(
    task_id: str,
    revision: int | None = Query(default=None, ge=1),
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    workspace_id: str | None = Query(default=None),
) -> TaskKnowledgeSnapshotRead:
    context = _context(session, user, workspace_id, write=False)
    _task_in_workspace(session, task_id, context.workspace_id)
    snapshot = TaskKnowledgeService(session).get(
        task_id=task_id, workspace_id=context.workspace_id, revision=revision
    )
    if snapshot is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No knowledge snapshot for this task",
        )
    return TaskKnowledgeSnapshotRead.model_validate(snapshot)


@router.get("/tasks/{task_id}/history", response_model=TaskKnowledgeSnapshotList)
def task_knowledge_history(
    task_id: str,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    workspace_id: str | None = Query(default=None),
) -> TaskKnowledgeSnapshotList:
    context = _context(session, user, workspace_id, write=False)
    _task_in_workspace(session, task_id, context.workspace_id)
    snapshots = TaskKnowledgeService(session).history(
        task_id=task_id, workspace_id=context.workspace_id
    )
    return TaskKnowledgeSnapshotList(
        task_id=task_id,
        items=[TaskKnowledgeSnapshotRead.model_validate(item) for item in snapshots],
    )


@router.get("/stats", response_model=KnowledgeStats)
def knowledge_stats(
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    workspace_id: str | None = Query(default=None),
) -> KnowledgeStats:
    context = _context(session, user, workspace_id, write=False)
    stats = KnowledgeService(session, workspace_id=context.workspace_id).stats()
    return KnowledgeStats(**stats)
