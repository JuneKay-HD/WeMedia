"""Five-stage short-video review state machine.

Every transition is a server action: the client submits a stage, a decision,
the observed state version and an idempotency key. Gates never auto-advance.
Dependency invalidation lives here too: editing narration drops media assets,
rejecting a first frame drops only that shot's clip and the composed tracks,
and an approval always freezes the hash of the object it approved.
"""

from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.execution import WorkflowRun
from app.models.review import TaskReview
from app.models.task import ContentTask
from app.repositories.task_repository import TaskRepository
from app.schemas.task import TaskStatus
from app.services.workflow_execution import WorkflowExecutionService, content_hash
from app.workers.outbox import emit

STAGE_LABELS = {
    "text": "文案与分镜",
    "shots": "镜头首帧",
    "video": "视频画面",
    "audio": "配音",
    "final": "成品与发布确认",
}

GATE_STATUSES = {
    "text": {TaskStatus.WAITING_FOR_TEXT_REVIEW.value, TaskStatus.WAITING_FOR_REVIEW.value},
    "shots": {TaskStatus.WAITING_FOR_SHOT_REVIEW.value},
    "video": {TaskStatus.WAITING_FOR_VIDEO_REVIEW.value},
    "audio": {TaskStatus.WAITING_FOR_AUDIO_REVIEW.value},
    "final": {
        TaskStatus.WAITING_FOR_FINAL_REVIEW.value,
        TaskStatus.WAITING_FOR_MEDIA_REVIEW.value,
    },
}

RETRY_STAGE_BY_STATUS = {
    TaskStatus.AUDIO_QUEUED.value: "media",
    TaskStatus.WAITING_FOR_SHOT_REVIEW.value: "shots",
    TaskStatus.WAITING_FOR_VIDEO_REVIEW.value: "video",
    TaskStatus.WAITING_FOR_AUDIO_REVIEW.value: "audio",
    TaskStatus.WAITING_FOR_FINAL_REVIEW.value: "final",
    TaskStatus.WAITING_FOR_MEDIA_REVIEW.value: "final",
    TaskStatus.MEDIA_REVISION_REQUIRED.value: "final",
}

RETRY_STAGE_BY_NODE = {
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

STATUS_STAGE = {
    TaskStatus.PENDING.value: "text",
    TaskStatus.PLANNING.value: "text",
    TaskStatus.RETRIEVING.value: "text",
    TaskStatus.WRITING.value: "text",
    TaskStatus.WAITING_FOR_TEXT_REVIEW.value: "text",
    TaskStatus.WAITING_FOR_REVIEW.value: "text",
    TaskStatus.TEXT_REVISING.value: "text",
    TaskStatus.AUDIO_QUEUED.value: "shots",
    TaskStatus.GENERATING_AUDIO.value: "audio",
    TaskStatus.GENERATING_FIRST_FRAMES.value: "shots",
    TaskStatus.WAITING_FOR_SHOT_REVIEW.value: "shots",
    TaskStatus.GENERATING_VIDEO.value: "video",
    TaskStatus.WAITING_FOR_VIDEO_REVIEW.value: "video",
    TaskStatus.WAITING_FOR_AUDIO_REVIEW.value: "audio",
    TaskStatus.GENERATING_FINAL.value: "final",
    TaskStatus.WAITING_FOR_FINAL_REVIEW.value: "final",
    TaskStatus.WAITING_FOR_MEDIA_REVIEW.value: "final",
    TaskStatus.MEDIA_REVISION_REQUIRED.value: "final",
    TaskStatus.READY_TO_PUBLISH.value: "publish",
    TaskStatus.PUBLISHED.value: "publish",
    TaskStatus.WAITING_FOR_ASSETS.value: "publish",
    TaskStatus.FAILED.value: "error",
}


class WorkflowError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


# --- object hashes ---------------------------------------------------------


def shot_image_hash(shot: dict) -> str | None:
    image = shot.get("image") or {}
    return image.get("content_hash") or image.get("plan_hash")


def shot_clip_hash(shot: dict) -> str | None:
    clip = shot.get("clip") or {}
    return clip.get("content_hash") or clip.get("plan_hash")


def shot_set_hash(shots: list[dict]) -> str:
    return content_hash(
        [
            {"scene_id": shot.get("scene_id"), "image_hash": shot_image_hash(shot)}
            for shot in shots
        ]
    )


def audio_object_hash(audio_asset: dict | None) -> str | None:
    if not audio_asset or not audio_asset.get("path"):
        return None
    return content_hash(
        {
            "path": audio_asset.get("path"),
            "duration_seconds": audio_asset.get("duration_seconds"),
            "subtitle_path": audio_asset.get("subtitle_path"),
            "size_bytes": audio_asset.get("size_bytes"),
        }
    )


def video_object_hash(video_asset: dict | None) -> str | None:
    if not video_asset or not video_asset.get("path"):
        return None
    return content_hash(
        {
            "path": video_asset.get("path"),
            "duration_seconds": video_asset.get("duration_seconds"),
            "size_bytes": video_asset.get("size_bytes"),
            "filename": video_asset.get("filename"),
        }
    )


def source_object_hash(task: ContentTask) -> str | None:
    asset = task.video_source_asset or {}
    if not asset.get("path"):
        return None
    return content_hash(
        {
            "path": asset.get("path"),
            "duration_seconds": asset.get("duration_seconds"),
            "shots": [
                {"scene_id": shot.get("scene_id"), "clip": shot_clip_hash(shot)}
                for shot in (task.shots or [])
            ],
        }
    )


def latest_shot_review(reviews: list[TaskReview], shot_id: str) -> TaskReview | None:
    matches = [
        review for review in reviews if review.stage == "shots" and review.shot_id == shot_id
    ]
    return matches[-1] if matches else None


def shot_is_approved(shot: dict, reviews: list[TaskReview]) -> bool:
    current = shot_image_hash(shot)
    if not current:
        return False
    review = latest_shot_review(reviews, str(shot.get("scene_id")))
    return bool(
        review
        and review.decision == "approve"
        and review.object_hash
        and review.object_hash == current
    )


def all_shots_approved(task: ContentTask, reviews: list[TaskReview]) -> bool:
    shots = task.shots or []
    if not shots:
        return False
    return all(
        (shot.get("image") or {}).get("status") == "ready" and shot_is_approved(shot, reviews)
        for shot in shots
    )


def reviews_for(session: Session, task_id: str) -> list[TaskReview]:
    return list(
        session.scalars(
            select(TaskReview)
            .where(TaskReview.task_id == task_id)
            .order_by(TaskReview.reviewed_at, TaskReview.id)
        )
    )


# --- queueing --------------------------------------------------------------


def queue_stage_run(
    session: Session,
    task: ContentTask,
    stage: str,
    *,
    status: str,
    node: str,
) -> WorkflowRun:
    """Create a durable run + outbox event and move the task into its queued state."""
    repository = TaskRepository(session)
    ledger = WorkflowExecutionService(session)
    fingerprint = {
        "stage": stage,
        "content": task.content or {},
        "audio": audio_object_hash(task.audio_asset),
        "shots": [
            {"scene_id": shot.get("scene_id"), "image": shot_image_hash(shot)}
            for shot in (task.shots or [])
        ],
        "source": source_object_hash(task),
    }
    run = ledger.create_run(
        task_id=task.id,
        stage=stage,
        input_hash=content_hash(fingerprint),
    )
    emit(
        session,
        workspace_id=task.workspace_id,
        event_type="workflow.run.requested",
        aggregate_id=task.id,
        payload={"run_id": run.id, "stage": stage},
    )
    repository._bump(task)
    task.status = status
    task.current_node = node
    session.add(task)
    session.flush()
    return run


# --- transition service ----------------------------------------------------


class WorkflowReviewService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.repository = TaskRepository(session)

    # -- helpers -----------------------------------------------------------
    def _reviews(self, task: ContentTask) -> list[TaskReview]:
        return reviews_for(self.session, task.id)

    def _check_version(self, task: ContentTask, expected: int | None) -> None:
        """Atomically reserve the observed version.

        A plain read-then-write check lets two concurrent reviewers both pass.
        The conditional UPDATE makes exactly one winner; the loser receives a
        409 before any paid generation is queued.
        """
        if expected is None:
            return
        rows = self.session.execute(
            update(ContentTask)
            .where(ContentTask.id == task.id, ContentTask.state_version == expected)
            .values(state_version=ContentTask.state_version + 1)
        ).rowcount
        if rows != 1:
            raise WorkflowError(
                "version_conflict",
                "任务状态已变化，请刷新后重试（可能有人同时审核）",
            )
        self.session.refresh(task)

    def _idempotent(self, task: ContentTask, key: str | None) -> bool:
        if not key:
            return False
        existing = self.session.scalar(
            select(TaskReview).where(
                TaskReview.task_id == task.id, TaskReview.idempotency_key == key
            )
        )
        return existing is not None

    def _require_gate(self, task: ContentTask, stage: str) -> None:
        if task.status not in GATE_STATUSES.get(stage, set()):
            raise WorkflowError(
                "not_at_gate",
                f"当前状态 {task.status} 不在 {STAGE_LABELS.get(stage, stage)} 审核点",
            )

    def _record(
        self,
        task: ContentTask,
        *,
        stage: str,
        decision: str,
        comment: str | None,
        actor_id: str | None,
        shot_id: str | None = None,
        object_kind: str | None = None,
        object_hash: str | None = None,
        idempotency_key: str | None = None,
    ) -> TaskReview:
        return self.repository.add_review(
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

    def _find_shot(self, task: ContentTask, shot_id: str) -> dict:
        for shot in task.shots or []:
            if str(shot.get("scene_id")) == shot_id:
                return shot
        raise WorkflowError("unknown_shot", f"镜头 {shot_id} 不存在")

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(UTC).isoformat()

    # -- text --------------------------------------------------------------
    def _text_decision(
        self,
        task: ContentTask,
        decision: str,
        *,
        comment: str | None,
        actor_id: str | None,
        key: str | None,
    ):
        if decision == "approve":
            if task.content_kind == "short_video":
                next_status, next_node = TaskStatus.AUDIO_QUEUED.value, "media_queue"
                run_stage = "media"
            elif task.content_kind == "image_post":
                next_status, next_node = TaskStatus.WAITING_FOR_ASSETS.value, "asset_wait"
                run_stage = None
            else:
                next_status, next_node = TaskStatus.READY_TO_PUBLISH.value, "publish_ready"
                run_stage = None
        else:
            next_status, next_node = TaskStatus.TEXT_REVISING.value, "text_revision"
            run_stage = None

        task.review_decision = decision
        task.review_comment = comment
        task.reviewed_at = datetime.now(UTC)
        task.status = next_status
        task.current_node = next_node
        self.repository._bump(task)
        self._record(
            task,
            stage="text",
            decision=decision,
            comment=comment,
            actor_id=actor_id,
            object_kind="content_revision",
            object_hash=self.repository.content_hash(task.content),
            idempotency_key=key,
        )
        run = None
        if run_stage is not None:
            run = queue_stage_run(
                self.session,
                task,
                run_stage,
                status=TaskStatus.AUDIO_QUEUED.value
                if run_stage == "media"
                else next_status,
                node=next_node,
            )
        self.session.add(task)
        self.session.flush()
        return task, run

    # -- shots -------------------------------------------------------------
    def review_shot(
        self,
        task: ContentTask,
        *,
        shot_id: str,
        decision: str,
        comment: str | None,
        actor_id: str | None,
        expected_version: int | None,
        idempotency_key: str | None,
        object_hash: str | None,
    ):
        if self._idempotent(task, idempotency_key):
            return task, None
        self._require_gate(task, "shots")
        self._check_version(task, expected_version)
        shot = self._find_shot(task, shot_id)
        image = shot.get("image") or {}
        if image.get("status") != "ready":
            raise WorkflowError("asset_not_ready", f"镜头 {shot_id} 的首帧尚未生成完成")
        current_hash = shot_image_hash(shot)
        if object_hash and current_hash != object_hash:
            raise WorkflowError("stale_object", "首帧已被重新生成，请刷新后审核新版本")

        review = self._record(
            task,
            stage="shots",
            decision=decision,
            comment=comment,
            actor_id=actor_id,
            shot_id=shot_id,
            object_kind="first_frame",
            object_hash=current_hash,
            idempotency_key=idempotency_key,
        )
        shot["image_review"] = {
            "decision": decision,
            "object_hash": current_hash,
            "comment": comment,
            "actor_id": actor_id,
            "reviewed_at": self._now_iso(),
            "review_id": review.id,
        }
        run = None
        if decision == "reject":
            image["status"] = "rejected"
            # A rejected frame invalidates only this shot's clip plus every
            # composed track that depended on it.
            shot["clip"] = None
            task.video_source_asset = None
            task.video_asset = None
            run = queue_stage_run(
                self.session,
                task,
                "shots",
                status=TaskStatus.GENERATING_FIRST_FRAMES.value,
                node="first_frames",
            )
        self.repository._bump(task)
        task.shots = list(task.shots or [])
        self.session.add(task)
        self.session.flush()
        return task, run

    def next_stage(
        self,
        task: ContentTask,
        *,
        stage: str,
        comment: str | None,
        actor_id: str | None,
        expected_version: int | None,
        idempotency_key: str | None,
    ):
        if self._idempotent(task, idempotency_key):
            return task, None
        self._require_gate(task, stage)
        self._check_version(task, expected_version)
        if stage == "text":
            return self._text_decision(
                task, "approve", comment=comment, actor_id=actor_id, key=idempotency_key
            )
        if stage == "shots":
            reviews = self._reviews(task)
            if not all_shots_approved(task, reviews):
                raise WorkflowError(
                    "shots_pending",
                    "仍有镜头首帧未通过审核，全部通过后才能进入图生视频",
                )
            self._record(
                task,
                stage="shots",
                decision="approve",
                comment=comment,
                actor_id=actor_id,
                object_kind="shot_set",
                object_hash=shot_set_hash(task.shots or []),
                idempotency_key=idempotency_key,
            )
            run = queue_stage_run(
                self.session,
                task,
                "video",
                status=TaskStatus.GENERATING_VIDEO.value,
                node="shots_video",
            )
            return task, run
        if stage == "video":
            if not task.video_source_asset:
                raise WorkflowError("asset_not_ready", "视频画面尚未生成")
            self._record(
                task,
                stage="video",
                decision="approve",
                comment=comment,
                actor_id=actor_id,
                object_kind="video_source",
                object_hash=source_object_hash(task),
                idempotency_key=idempotency_key,
            )
            if not (task.audio_asset and task.audio_asset.get("path")):
                # Picture review passed but narration was never completed:
                # generate it (and any picture changes) before gate 4.
                run = queue_stage_run(
                    self.session,
                    task,
                    "audio",
                    status=TaskStatus.GENERATING_AUDIO.value,
                    node="tts",
                )
                return task, run
            self.repository._bump(task)
            task.status = TaskStatus.WAITING_FOR_AUDIO_REVIEW.value
            task.current_node = "audio_review"
            self.session.add(task)
            self.session.flush()
            return task, None
        if stage == "audio":
            if not (task.audio_asset and task.audio_asset.get("path")):
                raise WorkflowError("asset_not_ready", "配音尚未生成")
            self._record(
                task,
                stage="audio",
                decision="approve",
                comment=comment,
                actor_id=actor_id,
                object_kind="audio",
                object_hash=audio_object_hash(task.audio_asset),
                idempotency_key=idempotency_key,
            )
            run = queue_stage_run(
                self.session,
                task,
                "final",
                status=TaskStatus.GENERATING_FINAL.value,
                node="final_queue",
            )
            return task, run
        if stage == "final":
            if not task.video_asset:
                raise WorkflowError("asset_not_ready", "最终成片尚未生成")
            from app.services.assets import AssetError, AssetService

            try:
                AssetService(self.session).register_generated_video(
                    task, actor_id=actor_id
                )
            except AssetError as exc:
                raise WorkflowError("asset_not_ready", str(exc)) from exc
            self._record(
                task,
                stage="final",
                decision="approve",
                comment=comment,
                actor_id=actor_id,
                object_kind="final_video",
                object_hash=video_object_hash(task.video_asset),
                idempotency_key=idempotency_key,
            )
            self.repository._bump(task)
            task.status = TaskStatus.READY_TO_PUBLISH.value
            task.current_node = "publish_ready"
            self.session.add(task)
            self.session.flush()
            return task, None
        raise WorkflowError("unknown_stage", f"未知审核阶段 {stage}")

    # -- rejects -----------------------------------------------------------
    def reject(
        self,
        task: ContentTask,
        *,
        stage: str,
        shot_id: str | None,
        comment: str | None,
        actor_id: str | None,
        expected_version: int | None,
        idempotency_key: str | None,
    ):
        if stage == "shots" and shot_id:
            return self.review_shot(
                task,
                shot_id=shot_id,
                decision="reject",
                comment=comment,
                actor_id=actor_id,
                expected_version=expected_version,
                idempotency_key=idempotency_key,
                object_hash=None,
            )
        if self._idempotent(task, idempotency_key):
            return task, None
        self._require_gate(task, stage)
        self._check_version(task, expected_version)
        if stage == "text":
            return self._text_decision(
                task, "reject", comment=comment, actor_id=actor_id, key=idempotency_key
            )
        if stage == "shots":
            # Stage-level rejection: every frame goes back for regeneration.
            for shot in task.shots or []:
                if (shot.get("image") or {}).get("status") == "ready":
                    shot["image"]["status"] = "rejected"
                shot["clip"] = None
            task.video_source_asset = None
            task.video_asset = None
            self._record(
                task,
                stage="shots",
                decision="reject",
                comment=comment,
                actor_id=actor_id,
                object_kind="shot_set",
                object_hash=shot_set_hash(task.shots or []),
                idempotency_key=idempotency_key,
            )
            run = queue_stage_run(
                self.session,
                task,
                "shots",
                status=TaskStatus.GENERATING_FIRST_FRAMES.value,
                node="first_frames",
            )
            return task, run
        if stage == "video":
            for shot in task.shots or []:
                if (shot.get("clip") or {}).get("status") == "ready":
                    shot["clip"]["status"] = "rejected"
            task.video_source_asset = None
            task.video_asset = None
            self._record(
                task,
                stage="video",
                decision="reject",
                comment=comment,
                actor_id=actor_id,
                object_kind="video_source",
                object_hash=source_object_hash(task),
                idempotency_key=idempotency_key,
            )
            run = queue_stage_run(
                self.session,
                task,
                "video",
                status=TaskStatus.GENERATING_VIDEO.value,
                node="shots_video",
            )
            return task, run
        if stage == "audio":
            task.audio_asset = None
            task.video_source_asset = None
            task.video_asset = None
            for shot in task.shots or []:
                shot["clip"] = None
            self._record(
                task,
                stage="audio",
                decision="reject",
                comment=comment,
                actor_id=actor_id,
                object_kind="audio",
                object_hash=None,
                idempotency_key=idempotency_key,
            )
            run = queue_stage_run(
                self.session,
                task,
                "audio",
                status=TaskStatus.GENERATING_AUDIO.value,
                node="tts",
            )
            return task, run
        if stage == "final":
            self._record(
                task,
                stage="final",
                decision="reject",
                comment=comment,
                actor_id=actor_id,
                object_kind="final_video",
                object_hash=video_object_hash(task.video_asset),
                idempotency_key=idempotency_key,
            )
            self.repository._bump(task)
            if task.shots:
                task.status = TaskStatus.WAITING_FOR_AUDIO_REVIEW.value
                task.current_node = "audio_review"
            else:
                # Legacy single-render tasks keep their original reject path.
                task.status = TaskStatus.MEDIA_REVISION_REQUIRED.value
                task.current_node = "media_revision"
            self.session.add(task)
            self.session.flush()
            return task, None
        raise WorkflowError("unknown_stage", f"未知审核阶段 {stage}")

    def _record_action(
        self,
        task: ContentTask,
        *,
        action: str,
        comment: str | None,
        actor_id: str | None,
        idempotency_key: str | None,
    ) -> None:
        """Persist a non-review action receipt so retries are idempotent too."""
        self._record(
            task,
            stage="action",
            decision=action,
            comment=comment,
            actor_id=actor_id,
            object_kind="action",
            idempotency_key=idempotency_key,
        )

    # -- previous / retry --------------------------------------------------
    def previous(
        self,
        task: ContentTask,
        *,
        stage: str,
        expected_version: int | None,
        actor_id: str | None = None,
        idempotency_key: str | None = None,
    ):
        if self._idempotent(task, idempotency_key):
            return task, None
        self._require_gate(task, stage)
        self._check_version(task, expected_version)
        targets = {
            # The first gate's "previous" returns to draft editing instead of
            # pretending there is an earlier stage.
            "text": (TaskStatus.TEXT_REVISING.value, "text_revision"),
            "shots": (TaskStatus.WAITING_FOR_TEXT_REVIEW.value, "text_review"),
            "video": (TaskStatus.WAITING_FOR_SHOT_REVIEW.value, "shot_review"),
            "audio": (TaskStatus.WAITING_FOR_VIDEO_REVIEW.value, "video_review"),
            "final": (TaskStatus.WAITING_FOR_AUDIO_REVIEW.value, "audio_review"),
        }
        if stage not in targets:
            raise WorkflowError("no_previous", "已经是第一个阶段")
        status, node = targets[stage]
        self._record_action(
            task,
            action="previous",
            comment=None,
            actor_id=actor_id,
            idempotency_key=idempotency_key,
        )
        self.repository._bump(task)
        task.status = status
        task.current_node = node
        self.session.add(task)
        self.session.flush()
        return task, None

    def retry(
        self,
        task: ContentTask,
        *,
        stage: str,
        idempotency_key: str | None = None,
        expected_version: int | None = None,
        actor_id: str | None = None,
    ):
        if self._idempotent(task, idempotency_key):
            return task, None
        # Retrying is only legal for the stage the task currently sits on (or
        # the stage that failed), never for a future gate.
        retry_stage = RETRY_STAGE_BY_STATUS.get(task.status)
        if retry_stage is None and task.status == TaskStatus.FAILED.value:
            retry_stage = RETRY_STAGE_BY_NODE.get(task.current_node or "")
        if stage != retry_stage:
            raise WorkflowError(
                "not_at_gate",
                f"当前状态 {task.status} 不能重试 {STAGE_LABELS.get(stage, stage)}",
            )
        self._check_version(task, expected_version)
        stages = {
            "media": ("media", TaskStatus.AUDIO_QUEUED.value, "media_queue"),
            "shots": (
                "shots",
                TaskStatus.GENERATING_FIRST_FRAMES.value,
                "first_frames",
            ),
            "video": ("video", TaskStatus.GENERATING_VIDEO.value, "shots_video"),
            "audio": ("audio", TaskStatus.GENERATING_AUDIO.value, "tts"),
            "final": ("final", TaskStatus.GENERATING_FINAL.value, "final_queue"),
        }
        if stage not in stages:
            raise WorkflowError("no_retry", "该阶段没有可重试的生成任务")
        run_stage, status, node = stages[stage]
        if run_stage == "shots":
            for shot in task.shots or []:
                image = shot.get("image") or {}
                if image.get("status") in {"failed", "rejected"}:
                    image["status"] = "pending"
                    shot["clip"] = None
            task.video_source_asset = None
            task.video_asset = None
        elif run_stage == "video":
            for shot in task.shots or []:
                clip = shot.get("clip") or {}
                if clip.get("status") in {"failed", "rejected"}:
                    clip["status"] = "pending"
            task.video_source_asset = None
            task.video_asset = None
        elif run_stage == "audio":
            task.audio_asset = None
            task.video_source_asset = None
            task.video_asset = None
        elif run_stage == "final":
            task.video_asset = None
        self._record_action(
            task,
            action="retry",
            comment=None,
            actor_id=actor_id,
            idempotency_key=idempotency_key,
        )
        run = queue_stage_run(
            self.session, task, run_stage, status=status, node=node
        )
        return task, run
