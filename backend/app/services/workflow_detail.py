"""Stable workflow DTO for the task detail workbench.

The frontend renders and submits from this projection only; it never infers
the state machine itself. Local filesystem paths are deliberately not exposed;
media is reached through short-lived, path-scoped tokens issued separately.
"""

from sqlalchemy.orm import Session

from app.models.task import ContentTask
from app.schemas.task import TaskRead, TaskStatus
from app.schemas.workflow import (
    WorkflowAction,
    WorkflowActions,
    WorkflowDetail,
    WorkflowReviewRead,
    WorkflowShot,
    WorkflowStage,
)
from app.services.workflow_reviews import (
    STAGE_LABELS,
    STATUS_STAGE,
    audio_object_hash,
    latest_shot_review,
    reviews_for,
    shot_image_hash,
    source_object_hash,
    video_object_hash,
)

STAGE_KEYS = ("text", "shots", "video", "audio", "final")
_GENERATING = {
    "text": {
        TaskStatus.PENDING.value,
        TaskStatus.PLANNING.value,
        TaskStatus.RETRIEVING.value,
        TaskStatus.WRITING.value,
    },
    "shots": {TaskStatus.AUDIO_QUEUED.value, TaskStatus.GENERATING_FIRST_FRAMES.value},
    "video": {TaskStatus.GENERATING_VIDEO.value},
    "audio": {TaskStatus.GENERATING_AUDIO.value},
    "final": {TaskStatus.GENERATING_FINAL.value},
}
_GATES = {
    "text": {TaskStatus.WAITING_FOR_TEXT_REVIEW.value, TaskStatus.WAITING_FOR_REVIEW.value},
    "shots": {TaskStatus.WAITING_FOR_SHOT_REVIEW.value},
    "video": {TaskStatus.WAITING_FOR_VIDEO_REVIEW.value},
    "audio": {TaskStatus.WAITING_FOR_AUDIO_REVIEW.value},
    "final": {
        TaskStatus.WAITING_FOR_FINAL_REVIEW.value,
        TaskStatus.WAITING_FOR_MEDIA_REVIEW.value,
    },
}
_NODE_STAGE = {
    "planner": "text",
    "rag": "text",
    "writer": "text",
    "text_review": "text",
    "text_revision": "text",
    "media": "shots",
    "media_queue": "shots",
    "first_frames": "shots",
    "shot_review": "shots",
    "shot_review_gate": "shots",
    "shots_video": "video",
    "clips": "video",
    "video_queue": "video",
    "video_review": "video",
    "video_review_gate": "video",
    "tts": "audio",
    "audio_review": "audio",
    "audio_review_gate": "audio",
    "final_queue": "final",
    "final": "final",
    "final_mux": "final",
    "final_review": "final",
    "final_review_gate": "final",
    "media_review": "final",
    "publish_ready": "publish",
}


def _action(enabled: bool, reason: str | None = None) -> WorkflowAction:
    return WorkflowAction(enabled=enabled, reason=None if enabled else reason)


def _disabled(reason: str) -> WorkflowAction:
    return WorkflowAction(enabled=False, reason=reason)


def _latest(reviews, stage: str, shot_id: str | None = None):
    matches = [
        review
        for review in reviews
        if review.stage == stage and (shot_id is None or review.shot_id == shot_id)
    ]
    return matches[-1] if matches else None


def _gate_state(
    state_reviews,
    *,
    stage: str,
    current_hash: str | None,
    gate: bool,
    generating: bool,
    ready: bool,
    legacy_stages: tuple[str, ...] = (),
) -> str:
    review = _latest(state_reviews, stage)
    if review is None:
        for legacy in legacy_stages:
            review = _latest(state_reviews, legacy)
            if review is not None:
                break
    if review is not None:
        matches_current = bool(current_hash and review.object_hash == current_hash)
        if review.decision == "approve" and matches_current:
            return "approved"
        if review.decision == "reject" and (matches_current or current_hash is None):
            return "rejected"
    if gate:
        return "waiting"
    if generating:
        return "generating"
    return "ready" if ready else "pending"


def _normalize_shots(task: ContentTask, reviews) -> list[WorkflowShot]:
    records = list(task.shots or [])
    if not records and task.video_asset:
        manifest = (task.video_asset or {}).get("shot_manifest") or {}
        records = list(manifest.get("shots") or [])
    shots: list[WorkflowShot] = []
    for index, record in enumerate(records, start=1):
        scene_id = str(record.get("scene_id") or f"scene-{index:03d}")
        image = record.get("image") or {}
        clip = record.get("clip") or {}
        review = latest_shot_review(reviews, scene_id)
        current_hash = shot_image_hash(record)
        image_status = str(image.get("status") or "missing")
        if (
            review is not None
            and review.decision == "reject"
            and review.object_hash == current_hash
        ):
            image_status = "rejected"
        shots.append(
            WorkflowShot(
                scene_id=scene_id,
                sequence=int(record.get("sequence") or index),
                narration=str(record.get("narration") or ""),
                subtitle=str(record.get("subtitle") or ""),
                image_prompt=str(record.get("image_prompt") or image.get("prompt") or ""),
                motion_prompt=str(record.get("motion_prompt") or ""),
                duration=record.get("duration"),
                slot_seconds=record.get("slot_seconds") or record.get("timeline_seconds"),
                image_status=image_status,
                image_hash=current_hash,
                clip_status=clip.get("status"),
                clip_hash=clip.get("content_hash") or clip.get("plan_hash"),
                review_decision=review.decision if review else None,
                review_comment=review.comment if review else None,
                reviewed_at=review.reviewed_at if review else None,
                error=image.get("error") or (clip.get("error") if clip else None),
                error_code=image.get("error_code")
                or (clip.get("error_code") if clip else None),
                next_retry_at=image.get("next_retry_at")
                or (clip.get("next_retry_at") if clip else None),
                image_url=f"/tasks/{task.id}/shots/{scene_id}/image",
                clip_url=f"/tasks/{task.id}/shots/{scene_id}/clip",
            )
        )
    return shots


def _stage(
    key: str,
    index: int,
    *,
    state: str,
    status: str,
    actions: WorkflowActions,
    progress: dict | None = None,
) -> WorkflowStage:
    return WorkflowStage(
        key=key,
        index=index,
        label=STAGE_LABELS[key],
        state=state,
        status=status,
        progress=progress or {},
        actions=actions,
    )


def _public_asset(asset: dict | None) -> dict | None:
    """Strip server filesystem paths; the browser uses scoped media tokens."""
    if not isinstance(asset, dict):
        return asset
    return {
        key: value
        for key, value in asset.items()
        if not key.endswith("_path") and key != "path"
    }


def _public_task(task) -> TaskRead:
    task_read = TaskRead.model_validate(task)
    shots = None
    if task_read.shots is not None:
        shots = [
            {
                **shot,
                "image": _public_asset(shot.get("image")),
                "clip": _public_asset(shot.get("clip")),
            }
            for shot in task_read.shots
        ]
    return task_read.model_copy(
        update={
            "shots": shots,
            "audio_asset": _public_asset(task_read.audio_asset),
            "video_asset": _public_asset(task_read.video_asset),
            "video_source_asset": _public_asset(task_read.video_source_asset),
        }
    )


def build_workflow(
    session: Session,
    task: ContentTask,
    *,
    can_operate: bool,
) -> WorkflowDetail:
    reviews = reviews_for(session, task.id)
    shots = _normalize_shots(task, reviews)
    status = task.status
    text_gate = status in _GATES["text"]
    shots_gate = status in _GATES["shots"]
    video_gate = status in _GATES["video"]
    audio_gate = status in _GATES["audio"]
    final_gate = status in _GATES["final"]
    failed = status == TaskStatus.FAILED.value
    current_stage = STATUS_STAGE.get(status, "text")
    if status == TaskStatus.FAILED.value:
        current_stage = _NODE_STAGE.get(task.current_node or "", "final")

    from app.repositories.task_repository import TaskRepository

    text_review = _latest(reviews, "text")
    current_content_hash = TaskRepository.content_hash(task.content)
    text_hash_match = bool(
        text_review
        and text_review.decision == "approve"
        and text_review.content_hash == current_content_hash
    )
    if text_gate:
        text_state = "waiting"
    elif text_hash_match:
        text_state = "approved"
    elif status == TaskStatus.TEXT_REVISING.value:
        text_state = "rejected"
    elif status in _GENERATING["text"]:
        text_state = "generating"
    else:
        text_state = "ready" if task.content else "pending"

    approved_count = sum(
        1
        for shot in shots
        if (r := latest_shot_review(reviews, shot.scene_id))
        and r.decision == "approve"
        and r.object_hash == shot.image_hash
    )
    ready_count = sum(1 for shot in shots if shot.image_status == "ready")
    rejected_count = sum(1 for shot in shots if shot.image_status == "rejected")
    shots_ok = bool(shots) and approved_count == len(shots)
    if shots_gate:
        shots_state = "waiting"
    elif status in _GENERATING["shots"]:
        shots_state = "generating"
    elif rejected_count:
        shots_state = "rejected"
    elif shots_ok and current_stage in {"video", "audio", "final", "publish"}:
        shots_state = "approved"
    else:
        shots_state = "ready" if shots and ready_count == len(shots) else "pending"

    video_state = _gate_state(
        reviews,
        stage="video",
        current_hash=source_object_hash(task),
        gate=video_gate,
        generating=status in _GENERATING["video"],
        ready=bool(task.video_source_asset),
    )
    audio_state = _gate_state(
        reviews,
        stage="audio",
        current_hash=audio_object_hash(task.audio_asset),
        gate=audio_gate,
        generating=status in _GENERATING["audio"],
        ready=bool(task.audio_asset and task.audio_asset.get("path")),
    )
    if status == TaskStatus.READY_TO_PUBLISH.value:
        final_state = "approved"
    elif status == TaskStatus.MEDIA_REVISION_REQUIRED.value:
        final_state = "rejected"
    else:
        final_state = _gate_state(
            reviews,
            stage="final",
            current_hash=video_object_hash(task.video_asset),
            gate=final_gate,
            generating=status in _GENERATING["final"],
            ready=bool(task.video_asset),
            legacy_stages=("media",),
        )

    def actions_for(key: str) -> WorkflowActions:
        if not can_operate:
            reason = "仅查看权限，不能审核"
            return WorkflowActions(
                previous=_disabled(reason),
                next=_disabled(reason),
                reject=_disabled(reason),
                retry=_disabled(reason),
            )
        if failed:
            retry_stage = _NODE_STAGE.get(task.current_node or "", key)
            retry_enabled = retry_stage == key and key in {"shots", "video", "audio", "final"}
            return WorkflowActions(
                retry=_action(retry_enabled, "当前阶段没有可重试的生成任务"),
                next=_disabled("任务已失败，请先重试"),
                reject=_disabled("任务已失败，请先重试"),
                previous=_disabled("任务已失败，请先重试"),
            )
        if key == "text":
            gate = text_gate and current_stage == "text"
            return WorkflowActions(
                next=_action(gate, "当前不在文案审核点"),
                reject=_action(gate, "当前不在文案审核点"),
                previous=_action(gate, "当前不在文案审核点"),
                retry=_disabled("文案阶段由内容生成自动重试"),
            )
        if key == "shots":
            gate = shots_gate
            return WorkflowActions(
                next=_action(
                    gate and shots_ok,
                    "仍有首帧未通过审核" if gate else "当前不在首帧审核点",
                ),
                reject=_action(gate, "当前不在首帧审核点"),
                previous=_action(gate, "当前不在首帧审核点"),
                retry=_action(gate or failed, "当前不在首帧审核点"),
            )
        staged_material = bool(task.shots)
        if key == "video":
            gate = video_gate
            return WorkflowActions(
                next=_action(gate, "当前不在视频画面审核点"),
                reject=_action(gate and staged_material, "当前不在视频画面审核点"),
                previous=_action(gate and staged_material, "当前不在视频画面审核点"),
                retry=_action((gate or failed) and staged_material, "当前不在视频画面审核点"),
            )
        if key == "audio":
            gate = audio_gate
            return WorkflowActions(
                next=_action(gate, "当前不在配音审核点"),
                reject=_action(gate and staged_material, "当前不在配音审核点"),
                previous=_action(gate and staged_material, "当前不在配音审核点"),
                retry=_action((gate or failed) and staged_material, "当前不在配音审核点"),
            )
        gate = final_gate
        return WorkflowActions(
            next=_action(gate, "当前不在成品确认点"),
            reject=_action(gate, "当前不在成品确认点"),
            previous=_action(gate and staged_material, "当前不在成品确认点"),
            retry=_action((gate or failed) and staged_material, "当前不在成品确认点"),
        )

    stages = [
        _stage(
            "text",
            1,
            state=text_state,
            status=status,
            actions=actions_for("text"),
            progress={"content_revision": task.content_revision_id},
        ),
        _stage(
            "shots",
            2,
            state=shots_state,
            status=status,
            actions=actions_for("shots"),
            progress={
                "total": len(shots),
                "ready": ready_count,
                "approved": approved_count,
                "rejected": rejected_count,
            },
        ),
        _stage(
            "video",
            3,
            state=video_state,
            status=status,
            actions=actions_for("video"),
            progress={"source_ready": bool(task.video_source_asset)},
        ),
        _stage(
            "audio",
            4,
            state=audio_state,
            status=status,
            actions=actions_for("audio"),
            progress={"audio_ready": bool(task.audio_asset)},
        ),
        _stage(
            "final",
            5,
            state=final_state,
            status=status,
            actions=actions_for("final"),
            progress={"video_ready": bool(task.video_asset)},
        ),
    ]

    task_read = _public_task(task)
    errors = list(task.errors or [])
    return WorkflowDetail(
        task=task_read,
        content_kind=task.content_kind,
        status=status,
        current_stage=current_stage,
        state_version=task.state_version,
        can_operate=can_operate,
        stages=stages,
        shots=shots,
        review_history=[_review_read(review) for review in reviews[-200:]],
        errors=errors,
        updated_at=task.updated_at,
    )


def _review_read(review) -> WorkflowReviewRead:
    return WorkflowReviewRead(
        id=review.id,
        stage=review.stage,
        decision=review.decision,
        shot_id=review.shot_id,
        object_kind=review.object_kind,
        object_hash=review.object_hash,
        comment=review.comment,
        actor_id=review.actor_id,
        reviewed_at=review.reviewed_at,
    )
