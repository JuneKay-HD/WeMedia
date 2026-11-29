"""Content task application service.

Owns the write transaction for task-level operations that are not part of the
workflow runner: cancellation and any future state transitions the API exposes.
The repository only flushes; the application service commits.
"""

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.models.execution import WorkflowRun
from app.repositories.task_repository import TaskRepository
from app.schemas.task import TaskStatus

CANCELLABLE_STATUSES = {
    TaskStatus.PENDING.value,
    TaskStatus.PLANNING.value,
    TaskStatus.RETRIEVING.value,
    TaskStatus.WRITING.value,
    TaskStatus.AUDIO_QUEUED.value,
    TaskStatus.GENERATING_AUDIO.value,
    TaskStatus.GENERATING_VIDEO.value,
    TaskStatus.GENERATING_FIRST_FRAMES.value,
    TaskStatus.GENERATING_FINAL.value,
}


class ContentTaskError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ContentTaskService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def request_cancel(self, task_id: str) -> None:
        """Mark the task failed and ask every live run to stop at its next node.

        Remote provider work that has already been accepted keeps whatever
        external fact it produced; we only stop local progress.
        """
        repository = TaskRepository(self.session)
        task = repository.get(task_id)
        if task is None:
            raise ContentTaskError("not_found", "Task not found")
        if task.status not in CANCELLABLE_STATUSES:
            raise ContentTaskError(
                "not_cancellable", f"Task in status {task.status} cannot be cancelled"
            )
        errors = list(task.errors or [])
        errors.append(
            {
                "node": task.current_node or "unknown",
                "message": "任务已取消",
                "occurred_at": datetime.now(UTC).isoformat(),
            }
        )
        repository.apply_state(
            task,
            {
                "status": TaskStatus.FAILED.value,
                "current_node": "cancelled",
                "errors": errors,
            },
        )
        for run in self.session.query(WorkflowRun).filter(
            WorkflowRun.task_id == task_id,
            WorkflowRun.status.in_({"pending", "running"}),
        ):
            run.cancel_requested = True
        self.session.commit()
