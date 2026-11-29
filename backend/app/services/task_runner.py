"""Workflow runner: execute content and media stages against the execution ledger.

The linear LangGraph pipelines stay checkpoint-free. The database ledger
(WorkflowRun/NodeExecution) is the only durable record of what ran, with which
inputs, and what it produced. This runner drives the declarative node lists one
node at a time so it can:

* atomically claim a run with a lease token and fence every write-back;
* record an append-only attempt before each external call;
* honour cancellation at node boundaries;
* reuse a valid TTS result when only the video stage needs a retry.

Leases renew every 30 seconds during provider calls and are fenced before write-back.
"""

import logging
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy.orm import Session

from app.agents.content_graph import CONTENT_AGENT_PIPELINE
from app.agents.media_graph import (
    MEDIA_AGENT_PIPELINE,
    MEDIA_AUDIO_PIPELINE,
    MEDIA_FINAL_PIPELINE,
    MEDIA_PREPARE_PIPELINE,
    MEDIA_SHOTS_PIPELINE,
    MEDIA_VIDEO_PIPELINE,
)
from app.core.database import SessionLocal
from app.core.exceptions import ProviderConfigurationError, ProviderResponseError
from app.models.execution import NodeExecution
from app.repositories.task_repository import TaskRepository
from app.schemas.task import TaskStatus
from app.services.heartbeat import heartbeat
from app.services.workflow_execution import (
    WorkflowExecutionService,
    content_hash,
)

logger = logging.getLogger(__name__)

STAGES = {"content": CONTENT_AGENT_PIPELINE, "media": MEDIA_AGENT_PIPELINE}

# Statuses a stage run may start from. The review service moves the task into
# the queued status before dispatch; a stale or unexpected status is refused.
QUEUED_STATUS_BY_STAGE = {
    "media": {TaskStatus.AUDIO_QUEUED.value},
    "shots": {TaskStatus.GENERATING_FIRST_FRAMES.value},
    "video": {TaskStatus.GENERATING_VIDEO.value},
    "audio": {TaskStatus.GENERATING_AUDIO.value},
    "final": {TaskStatus.GENERATING_FINAL.value},
}

STAGED_PIPELINES = {
    "shots": MEDIA_SHOTS_PIPELINE,
    "video": MEDIA_VIDEO_PIPELINE,
    "audio": MEDIA_AUDIO_PIPELINE,
    "final": MEDIA_FINAL_PIPELINE,
}


def _adopted_insights(session: Session, workspace_id: str | None) -> list[dict]:
    """Only human-adopted insights influence planning; failures never block."""
    if not workspace_id:
        return []
    try:
        from app.services.insights import InsightService

        return InsightService(session).adopted_insights(workspace_id)
    except Exception:  # pragma: no cover - defensive
        logger.exception("Failed to load adopted insights")
        return []


def _creator_preferences(session: Session, workspace_id: str | None) -> dict:
    if not workspace_id:
        return {}
    try:
        from app.services.insights import InsightService

        return InsightService(session).get_preferences(workspace_id)
    except Exception:  # pragma: no cover - defensive
        logger.exception("Failed to load creator preferences")
        return {}


def _node_input_hash(node: str, state: dict) -> str:
    """Fingerprint the inputs a node actually consumes.

    Downstream nodes derive from upstream outputs, so changing narration,
    content or retrieved context naturally changes the hashes of tts/video and
    invalidates reuse.
    """
    if node == "planner":
        return content_hash(
            {
                "topic": state.get("topic"),
                "target_platforms": state.get("target_platforms"),
                "target_length": state.get("target_length"),
                "style": state.get("style"),
                "content_kind": state.get("content_kind"),
                "adopted_insights": state.get("adopted_insights") or [],
                "creator_preferences": state.get("creator_preferences") or {},
            }
        )
    if node == "rag":
        return content_hash(state.get("plan") or {})
    if node == "writer":
        return content_hash(
            {
                "plan": state.get("plan") or {},
                "retrieved_context": state.get("retrieved_context") or [],
                "target_length": state.get("target_length"),
                "content_kind": state.get("content_kind"),
                "duration_seconds": state.get("duration_seconds"),
            }
        )
    if node == "review_gate":
        return content_hash(state.get("content") or {})
    if node == "tts":
        content = state.get("content") or {}
        return content_hash(
            {
                "narration": content.get("narration") or content.get("body") or "",
                "scenes": content.get("scenes") or [],
                "duration_seconds": state.get("duration_seconds"),
            }
        )
    if node == "video":
        return content_hash(
            {"content": state.get("content") or {}, "audio_asset": state.get("audio_asset") or {}}
        )
    if node == "first_frames":
        return content_hash(
            {
                "content": state.get("content") or {},
                "audio_duration": (state.get("audio_asset") or {}).get("duration_seconds"),
            }
        )
    if node == "clips":
        return content_hash(
            {
                "content": state.get("content") or {},
                "audio_duration": (state.get("audio_asset") or {}).get("duration_seconds"),
                "shots": [
                    {key: shot.get(key) for key in ("scene_id", "image", "clip")}
                    for shot in (state.get("shots") or [])
                ],
            }
        )
    if node == "final_mux":
        return content_hash(
            {
                "audio_asset": state.get("audio_asset") or {},
                "video_source_asset": state.get("video_source_asset") or {},
            }
        )
    if node == "media_review_gate":
        return content_hash(
            {
                "audio_asset": state.get("audio_asset") or {},
                "video_asset": state.get("video_asset") or {},
            }
        )
    return content_hash(state.get("content") or {})


def _node_metadata(node: str, state: dict) -> dict:
    """Extract provider/model/remote id/result reference from a node's output."""
    metadata: dict = {"provider": None, "model": None, "remote_task_id": None, "result_ref": None}
    if node == "planner":
        metadata["provider"] = (state.get("plan") or {}).get("provider")
        metadata["model"] = (state.get("plan") or {}).get("model")
    elif node == "writer":
        metadata["provider"] = (state.get("content") or {}).get("provider")
    elif node == "rag":
        metadata["provider"] = "knowledge"
    elif node == "tts":
        metadata["provider"] = (state.get("audio_asset") or {}).get("provider")
        metadata["model"] = (state.get("audio_asset") or {}).get("model")
        metadata["remote_task_id"] = (state.get("audio_asset") or {}).get("request_id")
        metadata["result_ref"] = (state.get("audio_asset") or {}).get("path")
    elif node == "video":
        metadata["provider"] = (state.get("video_asset") or {}).get("provider")
        metadata["model"] = (state.get("video_asset") or {}).get("model")
        asset = state.get("video_asset") or {}
        metadata["remote_task_id"] = asset.get("remote_task_id") or asset.get("request_id")
        metadata["result_ref"] = asset.get("path")
    elif node == "first_frames":
        images = [
            (shot.get("image") or {})
            for shot in (state.get("shots") or [])
            if (shot.get("image") or {}).get("path")
        ]
        metadata["provider"] = images[-1].get("provider") if images else None
        metadata["model"] = images[-1].get("model") if images else None
        metadata["result_ref"] = images[-1].get("path") if images else None
    elif node == "clips":
        metadata["provider"] = (state.get("video_source_asset") or {}).get("provider")
        metadata["model"] = (state.get("video_source_asset") or {}).get("model")
        metadata["result_ref"] = (state.get("video_source_asset") or {}).get("path")
    elif node == "final_mux":
        metadata["provider"] = (state.get("video_asset") or {}).get("provider")
        metadata["model"] = (state.get("video_asset") or {}).get("model")
        metadata["result_ref"] = (state.get("video_asset") or {}).get("path")
    return metadata


def _error_category(exc: Exception) -> str:
    if isinstance(exc, ProviderConfigurationError):
        return "CONFIGURATION"
    if isinstance(exc, ProviderResponseError):
        return "VALIDATION"
    return "UNKNOWN"


def _failed_state(repository: TaskRepository, task, node: str, exc: Exception) -> None:
    errors = list(task.errors or [])
    errors.append(
        {
            "node": node,
            "message": str(exc),
            "occurred_at": datetime.now(UTC).isoformat(),
        }
    )
    repository.apply_state(
        task,
        {"status": TaskStatus.FAILED.value, "current_node": node, "errors": errors},
    )


def _drive_pipeline(
    *,
    session: Session,
    run,
    task,
    state: dict,
    pipeline: tuple,
    config: dict | None,
    skip_nodes: set[str] | None = None,
) -> bool:
    """Run one linear pipeline against the ledger, one node at a time.

    Returns True when the run finished successfully; False when it failed or
    was cancelled (the run row is already terminal in both cases).
    """
    ledger = WorkflowExecutionService(session)
    repository = TaskRepository(session)
    skip = skip_nodes or set()

    claimed_token, claimed_owner = run.lease_token, run.lease_owner

    def renew_external():
        with SessionLocal() as renewal_session:
            return WorkflowExecutionService(renewal_session).renew(
                run.id, worker_id=claimed_owner, token=claimed_token
            )

    for node, node_fn in pipeline:
        if node in skip:
            continue

        # Cancellation is honoured at node boundaries; a cancellation set from
        # another session is visible because check_cancelled refreshes the row.
        if ledger.check_cancelled(run.id):
            ledger.finish_run(
                run,
                status="cancelled",
                token=run.lease_token,
                worker_id=run.lease_owner,
            )
            return False

        if not ledger.renew(run.id, worker_id=claimed_owner, token=claimed_token):
            return False

        execution = ledger.record_node(run.id, node=node, input_hash=_node_input_hash(node, state))
        session.commit()  # the attempt is durable before the external call

        try:
            with heartbeat(renew_external):
                if node == "rag" and config is not None:
                    update = node_fn(state, config)
                else:
                    update = node_fn(state)
        except Exception as exc:  # pragma: no cover - provider failures vary
            logger.exception("Node %s of run %s failed", node, run.id)
            session.rollback()
            if not ledger.renew(run.id, worker_id=claimed_owner, token=claimed_token):
                return False
            run = ledger.get_run(run.id)
            task = repository.get(task.id)
            execution = session.get(NodeExecution, execution.id)
            ledger.finish_node(
                execution,
                error=str(exc),
                error_category=_error_category(exc),
            )
            # A staged media failure still carries the planned shots and their
            # per-shot statuses; persist them so the detail view can show which
            # shots are reusable and retry only the failed ones.
            partial = getattr(exc, "state_update", None)
            if isinstance(partial, dict) and partial:
                repository.apply_state(task, partial)
            _failed_state(repository, task, node, exc)
            ledger.finish_run(
                run,
                status="failed",
                error=str(exc),
                token=run.lease_token if run else None,
                worker_id=run.lease_owner if run else None,
            )
            return False

        if not ledger.renew(run.id, worker_id=claimed_owner, token=claimed_token):
            session.rollback()
            return False
        state.update(update)
        repository.apply_state(task, update)
        metadata = _node_metadata(node, state)
        if metadata["provider"]:
            execution.provider = metadata["provider"]
        if metadata["model"]:
            execution.model = metadata["model"]
        ledger.finish_node(
            execution,
            result_ref=metadata["result_ref"],
            remote_task_id=metadata["remote_task_id"],
        )
        session.commit()

    ledger.finish_run(
        run,
        status="succeeded",
        token=run.lease_token,
        worker_id=run.lease_owner,
    )
    return True


def _claim_latest(session: Session, task_id: str, stage: str, worker_id: str):
    ledger = WorkflowExecutionService(session)
    run = ledger.latest_pending_run(task_id, stage)
    if run is None:
        return None
    if not ledger.claim(run.id, worker_id=worker_id):
        return None
    return ledger.get_run(run.id)


def run_generation_task(task_id: str, run_id: str | None = None) -> None:
    """Execute the content stage. In-process MVP; P5 hands this to a Worker."""
    worker_id = f"api-{uuid4().hex}"
    with SessionLocal() as session:
        repository = TaskRepository(session)
        task = repository.get(task_id)
        if task is None:
            logger.error("Task %s disappeared before workflow execution", task_id)
            return
        ledger = WorkflowExecutionService(session)
        if run_id is not None:
            run = ledger.get_run(run_id)
        else:
            run = ledger.latest_pending_run(task_id, "content")
        if run is None:
            logger.info("No pending content run for task %s", task_id)
            return
        if not ledger.claim(run.id, worker_id=worker_id):
            logger.warning("Content run %s for task %s lost the claim race", run.id, task_id)
            return
        run = ledger.get_run(run.id)
        task = repository.get(task_id)

        state = {
            "task_id": task.id,
            "topic": task.topic,
            "workspace_id": task.workspace_id,
            "target_platforms": task.target_platforms,
            "target_length": task.target_length,
            "duration_seconds": task.duration_seconds,
            "style": task.style,
            "content_kind": task.content_kind,
            "status": task.status,
            "errors": task.errors,
            "adopted_insights": _adopted_insights(session, task.workspace_id),
            "creator_preferences": _creator_preferences(session, task.workspace_id),
        }

        _drive_pipeline(
            session=session,
            run=run,
            task=task,
            state=state,
            pipeline=CONTENT_AGENT_PIPELINE,
            config={"configurable": {"session": session}},
        )


def _provider_is_staged() -> bool:
    from app.services.movie import get_video_provider, supports_staged_render

    try:
        return supports_staged_render(get_video_provider())
    except Exception:
        # Let the node surface the real configuration error through the ledger
        # instead of silently choosing the legacy pipeline.
        return True


def _pending_media_run(ledger: WorkflowExecutionService, task_id: str):
    for stage in ("media", "shots", "video", "audio", "final"):
        run = ledger.latest_pending_run(task_id, stage)
        if run is not None:
            return run
    return None


def _shot_targets(task, stage: str) -> list[str] | None:
    """Shots whose first frame or clip must be regenerated."""
    shots = task.shots or []
    if stage == "shots":
        targets = [
            str(shot.get("scene_id"))
            for shot in shots
            if (shot.get("image") or {}).get("status") in {"rejected", "failed", "pending"}
            or not (shot.get("image") or {}).get("path")
        ]
    elif stage == "video":
        targets = [
            str(shot.get("scene_id"))
            for shot in shots
            if (shot.get("clip") or {}).get("status") in {"rejected", "failed", "pending"}
            or not (shot.get("clip") or {}).get("path")
        ]
    else:
        targets = []
    return targets or None


def run_media_task(task_id: str, run_id: str | None = None) -> None:
    """Run one media stage and stop at its human review gate.

    Stages: ``media`` (TTS + first frames), ``shots`` (redo rejected first
    frames), ``video`` (clips + silent concat), ``audio`` (redo TTS) and
    ``final`` (mux narration/subtitles). Each stage is its own durable run.
    """
    worker_id = f"api-{uuid4().hex}"
    with SessionLocal() as session:
        repository = TaskRepository(session)
        task = repository.get(task_id)
        if task is None:
            logger.error("Task %s disappeared before media execution", task_id)
            return
        if task.content_kind != "short_video":
            logger.error(
                "Refusing to run the media stage for %s task %s",
                task.content_kind,
                task_id,
            )
            return

        ledger = WorkflowExecutionService(session)
        run = ledger.get_run(run_id) if run_id is not None else _pending_media_run(
            ledger, task_id
        )
        if run is None:
            logger.info("No pending media run for task %s", task_id)
            return
        stage = run.stage
        allowed = QUEUED_STATUS_BY_STAGE.get(stage)
        if allowed is None or task.status not in allowed:
            logger.warning(
                "Task %s is not queued for %s generation (status=%s)",
                task_id,
                stage,
                task.status,
            )
            return
        if not ledger.claim(run.id, worker_id=worker_id):
            logger.warning("Media run %s for task %s lost the claim race", run.id, task_id)
            return
        run = ledger.get_run(run.id)
        task = repository.get(task_id)

        # A valid narration result is reused when only pictures need a retry.
        # Text edits clear audio_asset (update_content), so a present asset is
        # proof the narration it was generated from is unchanged.
        reuse_audio = bool(task.audio_asset and task.audio_asset.get("path"))
        targets = _shot_targets(task, stage)

        state = {
            "task_id": task.id,
            "topic": task.topic,
            "duration_seconds": task.duration_seconds,
            "content": task.content or {},
            "shots": task.shots or [],
            "shot_targets": targets or [],
            "force_shots": stage == "shots" and bool(targets),
            "force_clips": stage == "video" and bool(targets),
            "audio_asset": task.audio_asset if reuse_audio else None,
            "video_source_asset": task.video_source_asset,
            "video_asset": task.video_asset,
            "status": task.status,
            "errors": task.errors,
        }

        def update_progress(status: str, current_node: str) -> None:
            state["current_node"] = current_node
            repository.apply_state(task, {"status": status, "current_node": current_node})

        state["progress_callback"] = update_progress

        if stage == "media":
            pipeline = (
                MEDIA_PREPARE_PIPELINE if _provider_is_staged() else MEDIA_AGENT_PIPELINE
            )
        else:
            pipeline = STAGED_PIPELINES[stage]

        skip_nodes = set()
        if reuse_audio and stage != "audio":
            skip_nodes.add("tts")

        _drive_pipeline(
            session=session,
            run=run,
            task=task,
            state=state,
            pipeline=pipeline,
            config=None,
            skip_nodes=skip_nodes,
        )
