"""Five-stage workflow detail and server-side review actions."""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import (
    WRITE_ROLES,
    assert_task_access,
    get_current_user,
    resolve_workspace_context,
)
from app.core.database import get_db
from app.core.runtime import local_dispatch_enabled
from app.models.workspace import User
from app.repositories.task_repository import TaskRepository
from app.schemas.workflow import (
    WorkflowDetail,
    WorkflowReviewRequest,
    WorkflowStepRequest,
)
from app.services.task_runner import run_media_task
from app.services.workflow_detail import build_workflow
from app.services.workflow_reviews import WorkflowError, WorkflowReviewService

router = APIRouter()

_STATUS_BY_CODE = {
    "not_found": status.HTTP_404_NOT_FOUND,
    "unknown_shot": status.HTTP_404_NOT_FOUND,
    "no_previous": status.HTTP_409_CONFLICT,
    "no_retry": status.HTTP_409_CONFLICT,
}


def _task_or_404(task_id: str, session: Session, user: User):
    task = TaskRepository(session).get(task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    assert_task_access(session, user, task.workspace_id)
    return task


def _detail(session: Session, task, *, can_operate: bool) -> WorkflowDetail:
    return build_workflow(session, task, can_operate=can_operate)


def _raise_workflow_error(exc: WorkflowError) -> None:
    raise HTTPException(
        status_code=_STATUS_BY_CODE.get(exc.code, status.HTTP_409_CONFLICT),
        detail={"code": exc.code, "message": str(exc)},
    ) from exc


def _dispatch(background_tasks: BackgroundTasks, task_id: str, run) -> None:
    if run is not None and local_dispatch_enabled():
        background_tasks.add_task(run_media_task, task_id, run.id)


def _commit_action(session: Session, task_id: str, task):
    """Commit, treating a concurrent duplicate idempotency key as success."""
    try:
        session.commit()
        return task
    except IntegrityError:
        session.rollback()
        return TaskRepository(session).get(task_id)


@router.get("/{task_id}/workflow", response_model=WorkflowDetail)
def get_workflow(
    task_id: str,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> WorkflowDetail:
    task = _task_or_404(task_id, session, user)
    context = resolve_workspace_context(
        session, user, task.workspace_id, {"owner", "editor", "viewer"}
    )
    return _detail(session, task, can_operate=context.role in WRITE_ROLES)


@router.post("/{task_id}/workflow/reviews", response_model=WorkflowDetail)
def submit_review(
    task_id: str,
    request: WorkflowReviewRequest,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> WorkflowDetail:
    task = _task_or_404(task_id, session, user)
    context = resolve_workspace_context(session, user, task.workspace_id, WRITE_ROLES)
    service = WorkflowReviewService(session)
    try:
        if request.stage == "shots" and request.shot_id:
            task, run = service.review_shot(
                task,
                shot_id=request.shot_id,
                decision=request.decision,
                comment=request.comment,
                actor_id=user.id,
                expected_version=request.expected_version,
                idempotency_key=request.idempotency_key,
                object_hash=None,
            )
        elif request.decision == "reject":
            task, run = service.reject(
                task,
                stage=request.stage,
                shot_id=request.shot_id,
                comment=request.comment,
                actor_id=user.id,
                expected_version=request.expected_version,
                idempotency_key=request.idempotency_key,
            )
        else:
            task, run = service.next_stage(
                task,
                stage=request.stage,
                comment=request.comment,
                actor_id=user.id,
                expected_version=request.expected_version,
                idempotency_key=request.idempotency_key,
            )
    except WorkflowError as exc:
        session.rollback()
        _raise_workflow_error(exc)
    task = _commit_action(session, task_id, task)
    _dispatch(background_tasks, task_id, run)
    session.refresh(task)
    return _detail(session, task, can_operate=context.role in WRITE_ROLES)


@router.post("/{task_id}/workflow/next", response_model=WorkflowDetail)
def next_stage(
    task_id: str,
    request: WorkflowStepRequest,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> WorkflowDetail:
    task = _task_or_404(task_id, session, user)
    context = resolve_workspace_context(session, user, task.workspace_id, WRITE_ROLES)
    service = WorkflowReviewService(session)
    try:
        task, run = service.next_stage(
            task,
            stage=request.stage,
            comment=request.comment,
            actor_id=user.id,
            expected_version=request.expected_version,
            idempotency_key=request.idempotency_key,
        )
    except WorkflowError as exc:
        session.rollback()
        _raise_workflow_error(exc)
    task = _commit_action(session, task_id, task)
    _dispatch(background_tasks, task_id, run)
    session.refresh(task)
    return _detail(session, task, can_operate=context.role in WRITE_ROLES)


@router.post("/{task_id}/workflow/previous", response_model=WorkflowDetail)
def previous_stage(
    task_id: str,
    request: WorkflowStepRequest,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> WorkflowDetail:
    task = _task_or_404(task_id, session, user)
    context = resolve_workspace_context(session, user, task.workspace_id, WRITE_ROLES)
    service = WorkflowReviewService(session)
    try:
        task, _ = service.previous(
            task,
            stage=request.stage,
            expected_version=request.expected_version,
            actor_id=user.id,
            idempotency_key=request.idempotency_key,
        )
    except WorkflowError as exc:
        session.rollback()
        _raise_workflow_error(exc)
    task = _commit_action(session, task_id, task)
    return _detail(session, task, can_operate=context.role in WRITE_ROLES)


@router.post("/{task_id}/workflow/retry", response_model=WorkflowDetail)
def retry_stage(
    task_id: str,
    request: WorkflowStepRequest,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> WorkflowDetail:
    task = _task_or_404(task_id, session, user)
    context = resolve_workspace_context(session, user, task.workspace_id, WRITE_ROLES)
    service = WorkflowReviewService(session)
    try:
        task, run = service.retry(
            task,
            stage=request.stage,
            idempotency_key=request.idempotency_key,
            expected_version=request.expected_version,
            actor_id=user.id,
        )
    except WorkflowError as exc:
        session.rollback()
        _raise_workflow_error(exc)
    task = _commit_action(session, task_id, task)
    _dispatch(background_tasks, task_id, run)
    session.refresh(task)
    return _detail(session, task, can_operate=context.role in WRITE_ROLES)
