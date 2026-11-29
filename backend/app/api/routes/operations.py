"""Workspace-scoped operational backlog and process heartbeat visibility."""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, resolve_workspace_context
from app.core.database import get_db
from app.models.execution import WorkflowRun
from app.models.publish_hub import OutboxEvent, PublishJob
from app.models.runtime import RuntimeLease
from app.models.task import ContentTask
from app.models.workspace import User

router = APIRouter()


@router.get("/operations")
def operations(
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    workspace_id: str | None = Query(default=None),
):
    workspace = resolve_workspace_context(session, user, workspace_id, {"owner"}).workspace_id
    now = datetime.now(UTC)
    outbox = dict(
        session.execute(
            select(OutboxEvent.status, func.count())
            .where(OutboxEvent.workspace_id == workspace)
            .group_by(OutboxEvent.status)
        ).all()
    )
    jobs = dict(
        session.execute(
            select(PublishJob.status, func.count())
            .where(PublishJob.workspace_id == workspace)
            .group_by(PublishJob.status)
        ).all()
    )
    oldest = session.scalar(
        select(func.min(OutboxEvent.created_at)).where(
            OutboxEvent.workspace_id == workspace, OutboxEvent.status == "pending"
        )
    )
    runs = session.scalar(
        select(func.count())
        .select_from(WorkflowRun)
        .join(ContentTask, WorkflowRun.task_id == ContentTask.id)
        .where(
            ContentTask.workspace_id == workspace,
            WorkflowRun.status == "running",
            WorkflowRun.lease_expires_at <= now,
        )
    )
    heartbeats = [
        {"name": row.name, "heartbeat_at": row.heartbeat_at, "expires_at": row.expires_at}
        for row in session.scalars(select(RuntimeLease).where(RuntimeLease.expires_at > now))
    ]
    return {
        "outbox": outbox,
        "oldest_pending_at": oldest,
        "publish_jobs": jobs,
        "reconciling": jobs.get("RECONCILING", 0),
        "expired_workflow_leases": runs,
        "live_processes": heartbeats,
        "broker_queue_depth": None,
        "note": "队列深度需独立 broker 监控，数据库积压不等于代理队列深度",
    }
