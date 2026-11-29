from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import assert_task_access, get_current_user, resolve_workspace_context
from app.core.database import get_db
from app.core.runtime import local_dispatch_enabled
from app.models.workspace import User
from app.repositories.task_repository import TaskRepository
from app.schemas.content import GeneratedContent
from app.schemas.task import (
    ReviewRequest,
    RevisionCompleteRequest,
    TaskRead,
    TaskStatus,
)
from app.services.task_runner import run_media_task
from app.services.workflow_execution import WorkflowExecutionService, content_hash
from app.workers.outbox import emit

router = APIRouter()


def get_task_or_404(task_id: str, session: Session, user=None):
    task = TaskRepository(session).get(task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    if user is not None:
        assert_task_access(session, user, task.workspace_id)
    return task


def _queue_media_run(session: Session, task) -> str:
    """Persist a media-stage run + outbox event in the same transaction."""
    run = WorkflowExecutionService(session).create_run(
        task_id=task.id,
        stage="media",
        input_hash=content_hash(task.content),
    )
    emit(
        session,
        workspace_id=task.workspace_id,
        event_type="workflow.run.requested",
        aggregate_id=task.id,
        payload={"run_id": run.id, "stage": "media"},
    )
    return run.id


@router.get("/{task_id}", response_model=TaskRead)
def get_task(
    task_id: str,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> TaskRead:
    return TaskRead.model_validate(get_task_or_404(task_id, session, user))


@router.post("/{task_id}/review", response_model=TaskRead)
def review_task(
    task_id: str,
    review: ReviewRequest,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> TaskRead:
    task = get_task_or_404(task_id, session, user)
    resolve_workspace_context(session, user, task.workspace_id, {"owner", "editor"})
    reviewable_statuses = {
        TaskStatus.WAITING_FOR_TEXT_REVIEW.value,
        TaskStatus.WAITING_FOR_REVIEW.value,
        TaskStatus.WAITING_FOR_MEDIA_REVIEW.value,
    }
    if task.status not in reviewable_statuses:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Task in status {task.status} cannot be reviewed",
        )
    reviewed_task = TaskRepository(session).review(
        task, review.decision, review.comment, actor_id=user.id
    )
    if (
        reviewed_task.status == TaskStatus.READY_TO_PUBLISH.value
        and reviewed_task.content_kind == "short_video"
        and reviewed_task.video_asset
    ):
        from app.services.assets import AssetError, AssetService

        try:
            AssetService(session).register_generated_video(
                reviewed_task, actor_id=user.id
            )
        except AssetError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"成片素材登记失败：{exc}",
            ) from exc
    if reviewed_task.status == TaskStatus.AUDIO_QUEUED.value:
        run_id = _queue_media_run(session, reviewed_task)
        session.commit()
        if local_dispatch_enabled():
            background_tasks.add_task(run_media_task, task.id, run_id)
    else:
        session.commit()
    return TaskRead.model_validate(reviewed_task)


@router.put("/{task_id}/content", response_model=TaskRead)
def update_rejected_content(
    task_id: str,
    content: GeneratedContent,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> TaskRead:
    task = get_task_or_404(task_id, session, user)
    resolve_workspace_context(session, user, task.workspace_id, {"owner", "editor"})
    editable = {
        TaskStatus.TEXT_REVISING.value,
        TaskStatus.WAITING_FOR_TEXT_REVIEW.value,
        TaskStatus.WAITING_FOR_REVIEW.value,
    }
    if task.status not in editable:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Task in status {task.status} cannot be edited",
        )
    updated = TaskRepository(session).update_content(task, content, actor_id=user.id)
    # Editing from the review gate enters the explicit revision state, so the
    # operator can finish editing and re-approve the frozen revision.
    review_statuses = {
        TaskStatus.WAITING_FOR_TEXT_REVIEW.value,
        TaskStatus.WAITING_FOR_REVIEW.value,
    }
    if task.status in review_statuses:
        updated.status = TaskStatus.TEXT_REVISING.value
        updated.current_node = "text_revision"
        session.add(updated)
    session.commit()
    return TaskRead.model_validate(updated)


@router.post("/{task_id}/revision/complete", response_model=TaskRead)
def complete_text_revision(
    task_id: str,
    completion: RevisionCompleteRequest,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> TaskRead:
    task = get_task_or_404(task_id, session, user)
    resolve_workspace_context(session, user, task.workspace_id, {"owner", "editor"})
    if task.status != TaskStatus.TEXT_REVISING.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Task in status {task.status} has no text revision to complete",
        )
    completed_task = TaskRepository(session).complete_revision(
        task, completion.comment, actor_id=user.id
    )
    if completed_task.status == TaskStatus.AUDIO_QUEUED.value:
        run_id = _queue_media_run(session, completed_task)
        session.commit()
        if local_dispatch_enabled():
            background_tasks.add_task(run_media_task, task.id, run_id)
    else:
        session.commit()
    return TaskRead.model_validate(completed_task)


_RETRY_STAGE_BY_NODE = {
    "media": "media",
    "media_queue": "media",
    "first_frames": "shots",
    "shot_review": "shots",
    "shot_review_gate": "shots",
    "shots_video": "video",
    "clips": "video",
    "video": "video",
    "video_review": "video",
    "video_review_gate": "video",
    "tts": "audio",
    "audio_review": "audio",
    "audio_review_gate": "audio",
    "final": "final",
    "final_mux": "final",
    "final_review": "final",
    "final_review_gate": "final",
}


@router.post("/{task_id}/media/retry", response_model=TaskRead)
def retry_media_generation(
    task_id: str,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> TaskRead:
    task = get_task_or_404(task_id, session, user)
    resolve_workspace_context(session, user, task.workspace_id, {"owner", "editor"})

    # New staged tasks retry one specific gate stage. Legacy tasks (no shots)
    # keep the original single media render path.
    if task.shots:
        stage = _RETRY_STAGE_BY_NODE.get(task.current_node or "")
        if task.status == TaskStatus.WAITING_FOR_SHOT_REVIEW.value:
            stage = "shots"
        elif task.status == TaskStatus.WAITING_FOR_VIDEO_REVIEW.value:
            stage = "video"
        elif task.status == TaskStatus.WAITING_FOR_AUDIO_REVIEW.value:
            stage = "audio"
        elif task.status in {
            TaskStatus.WAITING_FOR_FINAL_REVIEW.value,
            TaskStatus.MEDIA_REVISION_REQUIRED.value,
        }:
            stage = "final"
        retryable = task.status == TaskStatus.FAILED.value or task.status in {
            TaskStatus.WAITING_FOR_SHOT_REVIEW.value,
            TaskStatus.WAITING_FOR_VIDEO_REVIEW.value,
            TaskStatus.WAITING_FOR_AUDIO_REVIEW.value,
            TaskStatus.WAITING_FOR_FINAL_REVIEW.value,
            TaskStatus.MEDIA_REVISION_REQUIRED.value,
        }
        if not retryable or stage is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Task in status {task.status} cannot retry media generation",
            )
        from app.services.workflow_reviews import WorkflowError, WorkflowReviewService

        try:
            queued_task, run = WorkflowReviewService(session).retry(task, stage=stage)
        except WorkflowError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": exc.code, "message": str(exc)},
            ) from exc
        session.commit()
        if run is not None and local_dispatch_enabled():
            background_tasks.add_task(run_media_task, task.id, run.id)
        return TaskRead.model_validate(queued_task)

    retryable = task.status == TaskStatus.MEDIA_REVISION_REQUIRED.value or (
        task.status == TaskStatus.FAILED.value
        and task.current_node in {"media", "tts", "video"}
    )
    if not retryable:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Task in status {task.status} cannot retry media generation",
        )
    queued_task = TaskRepository(session).retry_media(task)
    run_id = _queue_media_run(session, queued_task)
    session.commit()
    if local_dispatch_enabled():
        background_tasks.add_task(run_media_task, task.id, run_id)
    return TaskRead.model_validate(queued_task)
