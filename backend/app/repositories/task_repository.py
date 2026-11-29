import hashlib
import json
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.execution import ContentRevision
from app.models.review import TaskReview
from app.models.task import ContentTask
from app.schemas.content import GeneratedContent
from app.schemas.task import TaskCreate, TaskStatus


class TaskRepository:
    """Data access for content tasks.

    The repository never commits: application services own the transaction so
    task state, run rows and outbox events are written atomically.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self, task_id: str, data: TaskCreate, workspace_id: str | None = None
    ) -> ContentTask:
        task = ContentTask(
            id=task_id,
            workspace_id=workspace_id,
            topic=data.topic,
            target_platforms=data.target_platforms,
            duration_seconds=data.duration_seconds,
            target_length=data.target_length,
            style=data.style,
            content_kind=data.content_kind.value,
            status=TaskStatus.PENDING.value,
            errors=[],
            state_version=0,
        )
        self.session.add(task)
        self.session.flush()
        return task

    def get(self, task_id: str) -> ContentTask | None:
        return self.session.get(ContentTask, task_id)

    def _bump(self, task: ContentTask) -> None:
        task.state_version += 1

    def apply_state(self, task: ContentTask, state: dict) -> ContentTask:
        for field in (
            "status",
            "current_node",
            "plan",
            "retrieved_context",
            "shots",
            "audio_asset",
            "video_source_asset",
            "video_asset",
            "errors",
        ):
            if field in state:
                setattr(task, field, state[field])
        if "content" in state and state["content"] is not None:
            # Every new or changed piece of content becomes an immutable
            # revision; identical regenerated content reuses the same row.
            self.save_content(task, state["content"], actor_id=None)
            return task
        self._bump(task)
        self.session.add(task)
        self.session.flush()
        return task

    def save_content(self, task: ContentTask, content: dict, *, actor_id: str | None) -> None:
        """Append an immutable content revision and point the task at it.

        Re-writing the exact same content (for example when a re-dispatched run
        regenerates identical output) reuses the existing revision instead of
        appending a duplicate.
        """
        serialized = json.dumps(content, ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
        latest = self.session.scalar(
            select(ContentRevision)
            .where(ContentRevision.task_id == task.id)
            .order_by(ContentRevision.revision.desc())
        )
        task.content = content
        if latest is not None and latest.content_hash == digest:
            task.content_revision_id = latest.id
            self._bump(task)
            self.session.add(task)
            self.session.flush()
            return
        revision = ContentRevision(
            id=str(uuid4()),
            task_id=task.id,
            revision=(latest.revision if latest else 0) + 1,
            content=content,
            content_hash=digest,
            created_by=actor_id,
        )
        self.session.add(revision)
        self.session.flush()
        task.content_revision_id = revision.id
        self._bump(task)
        self.session.add(task)
        self.session.flush()

    @staticmethod
    def content_hash(content: dict | None) -> str | None:
        if content is None:
            return None
        serialized = json.dumps(content, ensure_ascii=False, sort_keys=True).encode("utf-8")
        return hashlib.sha256(serialized).hexdigest()

    def add_review(
        self,
        task: ContentTask,
        *,
        stage: str,
        decision: str,
        comment: str | None,
        actor_id: str | None = None,
        shot_id: str | None = None,
        object_kind: str | None = None,
        object_hash: str | None = None,
        idempotency_key: str | None = None,
    ) -> TaskReview:
        """Public review writer used by the five-stage workflow service."""
        return self._add_review(
            task,
            stage=stage,
            decision=decision,
            comment=comment,
            actor_id=actor_id,
            shot_id=shot_id,
            object_kind=object_kind,
            object_hash=object_hash,
            idempotency_key=idempotency_key,
        )

    def _add_review(
        self,
        task: ContentTask,
        *,
        stage: str,
        decision: str,
        comment: str | None,
        actor_id: str | None = None,
        shot_id: str | None = None,
        object_kind: str | None = None,
        object_hash: str | None = None,
        idempotency_key: str | None = None,
    ) -> TaskReview:
        review = TaskReview(
            task_id=task.id,
            stage=stage,
            decision=decision,
            comment=comment,
            content_hash=self.content_hash(task.content),
            actor_id=actor_id,
            content_revision_id=task.content_revision_id,
            shot_id=shot_id,
            object_kind=object_kind,
            object_hash=object_hash,
            idempotency_key=idempotency_key,
        )
        self.session.add(review)
        return review

    @staticmethod
    def _text_approved_status(task: ContentTask) -> tuple[str, str]:
        """Only short videos continue into the media graph.

        Articles are ready for publish preparation once their text is approved.
        Image posts must have at least one approved, non-mock image asset
        before they count as publishable; otherwise they stop at
        WAITING_FOR_ASSETS until assets are uploaded and reviewed.
        """
        if task.content_kind == "short_video":
            return TaskStatus.AUDIO_QUEUED.value, "media_queue"
        if task.content_kind == "image_post":
            return TaskStatus.WAITING_FOR_ASSETS.value, "asset_wait"
        return TaskStatus.READY_TO_PUBLISH.value, "publish_ready"

    def review(
        self, task: ContentTask, decision: str, comment: str | None, actor_id: str | None = None
    ) -> ContentTask:
        text_review_statuses = {
            TaskStatus.WAITING_FOR_TEXT_REVIEW.value,
            TaskStatus.WAITING_FOR_REVIEW.value,
        }
        if task.status in text_review_statuses:
            stage = "text"
            if decision == "approve":
                next_status, next_node = self._text_approved_status(task)
            else:
                next_status, next_node = TaskStatus.TEXT_REVISING.value, "text_revision"
        elif task.status == TaskStatus.WAITING_FOR_MEDIA_REVIEW.value:
            stage = "media"
            next_status = (
                TaskStatus.READY_TO_PUBLISH.value
                if decision == "approve"
                else TaskStatus.MEDIA_REVISION_REQUIRED.value
            )
            next_node = "publish_ready" if decision == "approve" else "media_revision"
        else:
            raise ValueError(f"Task in status {task.status} cannot be reviewed")

        task.review_decision = decision
        task.review_comment = comment
        task.reviewed_at = datetime.now(UTC)
        task.status = next_status
        task.current_node = next_node
        self._bump(task)
        self._add_review(task, stage=stage, decision=decision, comment=comment, actor_id=actor_id)
        self.session.add(task)
        self.session.flush()
        return task

    def update_content(
        self, task: ContentTask, content: GeneratedContent, actor_id: str | None = None
    ) -> ContentTask:
        previous_narration = (task.content or {}).get("narration")
        task.content = content.model_dump()
        # A one-shot storyboard has no segment boundaries to preserve. Keep its
        # voiceover and subtitle aligned when a creator edits only narration.
        if (
            task.content_kind == "short_video"
            and len(task.content.get("scenes") or []) == 1
            and task.content.get("narration") != previous_narration
        ):
            scene = task.content["scenes"][0]
            narration = task.content.get("narration") or ""
            scene["narration"] = narration
            scene["subtitle"] = narration
        # Editing narration or storyboard invalidates every downstream media
        # artifact and approval; keep immutable revisions for the audit trail.
        task.audio_asset = None
        task.video_asset = None
        task.video_source_asset = None
        task.shots = None
        self.save_content(task, task.content, actor_id=actor_id)
        return task

    def complete_revision(
        self, task: ContentTask, comment: str | None, actor_id: str | None = None
    ) -> ContentTask:
        task.review_decision = "approve"
        task.review_comment = comment
        task.reviewed_at = datetime.now(UTC)
        task.status, task.current_node = self._text_approved_status(task)
        self._bump(task)
        self._add_review(task, stage="text", decision="approve", comment=comment, actor_id=actor_id)
        self.session.add(task)
        self.session.flush()
        return task

    def retry_media(self, task: ContentTask) -> ContentTask:
        # A video-only retry reuses the still-valid narration: keep the audio
        # asset unless the failure happened before a usable narration existed.
        task.video_asset = None
        task.video_source_asset = None
        task.shots = None
        if task.current_node == "tts" or not (
            task.audio_asset and task.audio_asset.get("path")
        ):
            task.audio_asset = None
        task.status = TaskStatus.AUDIO_QUEUED.value
        task.current_node = "media_queue"
        self._bump(task)
        self.session.add(task)
        self.session.flush()
        return task

    def advance_for_asset(self, task: ContentTask, status: str, node: str) -> None:
        task.status = status
        task.current_node = node
        self._bump(task)
        self.session.add(task)
        self.session.flush()
