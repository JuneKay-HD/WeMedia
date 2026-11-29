from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import WRITE_ROLES, get_current_user, resolve_workspace_context
from app.core.database import get_db
from app.core.runtime import local_dispatch_enabled
from app.models.task import ContentTask
from app.models.workspace import User
from app.repositories.task_repository import TaskRepository
from app.schemas.task import TaskCreate, TaskRead
from app.services.task_runner import run_generation_task
from app.services.workflow_execution import WorkflowExecutionService, content_hash
from app.workers.outbox import emit

router = APIRouter()


@router.post("", response_model=TaskRead, status_code=status.HTTP_202_ACCEPTED)
def create_task(
    data: TaskCreate,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    workspace_id: str | None = Query(default=None),
) -> TaskRead:
    context = resolve_workspace_context(session, user, workspace_id, WRITE_ROLES)
    repository = TaskRepository(session)
    task = repository.create(str(uuid4()), data, workspace_id=context.workspace_id)
    # Persist task + workflow run in one transaction before background dispatch.
    run = WorkflowExecutionService(session).create_run(
        task_id=task.id,
        stage="content",
        input_hash=content_hash(
            {
                "topic": task.topic,
                "target_platforms": task.target_platforms,
                "target_length": task.target_length,
                "style": task.style,
                "content_kind": task.content_kind,
            }
        ),
    )
    # Outbox event in the same transaction: a relay/worker can pick the run up
    # even when the request process dies before the background task runs.
    emit(
        session,
        workspace_id=context.workspace_id,
        event_type="workflow.run.requested",
        aggregate_id=task.id,
        payload={"run_id": run.id, "stage": "content"},
    )
    session.commit()
    if local_dispatch_enabled():
        background_tasks.add_task(run_generation_task, task.id, run.id)
    return TaskRead.model_validate(task)


@router.get("")
def list_tasks(
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    workspace_id: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    context = resolve_workspace_context(session, user, workspace_id, {"owner", "editor", "viewer"})
    query = select(ContentTask).where(ContentTask.workspace_id == context.workspace_id)
    total = session.scalar(select(func.count()).select_from(query.subquery()))
    items = session.scalars(
        query.order_by(ContentTask.created_at.desc(), ContentTask.id).offset(offset).limit(limit)
    )
    return {"items": [TaskRead.model_validate(t) for t in items], "total": total}
