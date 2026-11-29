"""Routes for platform accounts, content variants and publish approvals."""

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    status,
)
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, resolve_workspace_context, workspace_ids_for
from app.core.database import get_db
from app.core.runtime import local_dispatch_enabled
from app.models.workspace import User
from app.repositories.task_repository import TaskRepository
from app.schemas.publishing import (
    SUPPORTED_PLATFORMS,
    AccountRouteRead,
    ApprovalCreate,
    ApprovalRead,
    BundlePublishRequest,
    JobRead,
    ManualReportRequest,
    PlanCreate,
    PlanRead,
    PlanResponse,
    PlatformAccountCreate,
    PlatformAccountRead,
    PublishConnectionRead,
    PublishModeRead,
    PublishPreviewRead,
    PublishPreviewTarget,
    RescheduleRequest,
    VariantCreate,
    VariantRead,
)
from app.services.publishing import PublishingError, PublishingService
from app.services.publishing.bundles import (
    PublishBundleService,
    approved_publish_assets,
)
from app.services.publishing.capabilities import (
    ASSISTED_MODE,
    SERVER_MODE,
    capability_for,
)
from app.services.publishing.content import condensed_payload
from app.services.publishing.dispatcher import Dispatcher
from app.services.publishing.jobs import JobError, JobService
from app.services.publishing.plans import PlanService, tombstone_idempotency_key
from app.services.publishing.routing import resolve_publish_route

router = APIRouter()


def _job_error(exc: JobError) -> HTTPException:
    code = {
        "illegal_transition": status.HTTP_409_CONFLICT,
        "already_submitted": status.HTTP_409_CONFLICT,
        "terminal": status.HTTP_409_CONFLICT,
        "not_runnable": status.HTTP_409_CONFLICT,
        "leased": status.HTTP_409_CONFLICT,
        "lost_race": status.HTTP_409_CONFLICT,
        "mock_forbidden": status.HTTP_409_CONFLICT,
        "schedule_not_supported": status.HTTP_409_CONFLICT,
    }.get(exc.code, status.HTTP_400_BAD_REQUEST)
    return HTTPException(status_code=code, detail=str(exc))


def _workspace_id(session: Session, user: User, request: Request) -> str:
    roles = (
        {"owner", "editor"}
        if request.method not in {"GET", "HEAD"}
        else {"owner", "editor", "viewer"}
    )
    return resolve_workspace_context(
        session, user, request.query_params.get("workspace_id"), roles
    ).workspace_id


def _error(exc: PublishingError) -> HTTPException:
    code = {
        "duplicate_account": status.HTTP_409_CONFLICT,
        "idempotency_conflict": status.HTTP_409_CONFLICT,
        "target_conflict": status.HTTP_409_CONFLICT,
        "forbidden": status.HTTP_403_FORBIDDEN,
        "not_found": status.HTTP_404_NOT_FOUND,
        "account_not_found": status.HTTP_404_NOT_FOUND,
        "asset_not_found": status.HTTP_404_NOT_FOUND,
        "asset_not_approved": status.HTTP_409_CONFLICT,
        "mock_asset_blocked": status.HTTP_409_CONFLICT,
        "mock_forbidden": status.HTTP_409_CONFLICT,
        "account_inactive": status.HTTP_409_CONFLICT,
        "platform_mismatch": status.HTTP_409_CONFLICT,
        "missing_media": status.HTTP_409_CONFLICT,
        "duplicate_platform": status.HTTP_409_CONFLICT,
        "capability_blocked": status.HTTP_409_CONFLICT,
        "server_not_activated": status.HTTP_409_CONFLICT,
        "schedule_not_supported": status.HTTP_409_CONFLICT,
    }.get(exc.code, status.HTTP_400_BAD_REQUEST)
    return HTTPException(status_code=code, detail=str(exc))


def _account_read(account) -> PlatformAccountRead:
    return PlatformAccountRead(
        id=account.id,
        workspace_id=account.workspace_id,
        platform=account.platform,
        external_account_id=account.external_account_id,
        nickname=account.nickname,
        auth_type=account.auth_type,
        scopes=list(account.scopes),
        expires_at=account.expires_at,
        status=account.status,
        created_at=account.created_at,
        has_credential=bool(account.encrypted_credentials),
    )


# --- accounts --------------------------------------------------------------


@router.post(
    "/platform-accounts",
    response_model=PlatformAccountRead,
    status_code=status.HTTP_201_CREATED,
)
def create_account(
    request: Request,
    data: PlatformAccountCreate,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> PlatformAccountRead:
    service = PublishingService(session)
    try:
        account = service.create_account(
            _workspace_id(session, user, request),
            platform=data.platform,
            external_account_id=data.external_account_id,
            nickname=data.nickname,
            auth_type=data.auth_type,
            credential=data.credential,
            scopes=data.scopes,
            expires_at=data.expires_at,
        )
        session.commit()
    except PublishingError as exc:
        session.rollback()
        raise _error(exc) from exc
    return _account_read(account)


@router.get("/platform-accounts", response_model=list[PlatformAccountRead])
def list_accounts(
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> list[PlatformAccountRead]:
    service = PublishingService(session)
    return [_account_read(a) for a in service.list_accounts(_workspace_id(session, user, request))]


_PLATFORM_PUBLISH_URLS = {
    "bilibili": "https://member.bilibili.com/platform/upload/video/frame",
    "douyin": "https://creator.douyin.com/creator-micro/content/upload",
    "xiaohongshu": "https://creator.xiaohongshu.com/publish/publish",
    "weibo": "https://weibo.com/",
    "zhihu": "https://zhuanlan.zhihu.com/write",
    "kuaishou": "https://cp.kuaishou.com/article/publish/video",
}


@router.post("/tasks/{task_id}/publish-assets/ensure")
def ensure_publish_assets(
    request: Request,
    task_id: str,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> dict:
    """Backfill the approved final-video asset for tasks finished before it existed."""
    workspace_id = _workspace_id(session, user, request)
    task = TaskRepository(session).get(task_id)
    if task is None or task.workspace_id != workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    if task.content_kind == "short_video" and task.video_asset:
        from app.services.assets import AssetError, AssetService

        try:
            AssetService(session).register_generated_video(task, actor_id=user.id)
            session.commit()
        except AssetError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"成片素材登记失败：{exc}",
            ) from exc
    assets = approved_publish_assets(session, task)
    return {"approved_asset_ids": [asset.id for asset in assets]}


@router.get("/tasks/{task_id}/publish-preview", response_model=PublishPreviewRead)
def publish_preview(
    request: Request,
    task_id: str,
    visibility: str = Query(default="public", pattern="^(public|unlisted|private)$"),
    ai_disclosure: bool = Query(default=False),
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> PublishPreviewRead:
    task = TaskRepository(session).get(task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    context = resolve_workspace_context(
        session, user, task.workspace_id, {"owner", "editor", "viewer"}
    )
    if task.workspace_id != context.workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")

    assets = approved_publish_assets(session, task)
    asset_ids = [asset.id for asset in assets]
    if task.content_kind == "short_video" and not asset_ids:
        overall = "缺少已审核成片，请先完成最终成品审核"
    elif task.content_kind == "image_post" and not asset_ids:
        overall = "缺少已审核图片素材，请先上传并审核图片"
    else:
        overall = None

    targets: list[PublishPreviewTarget] = []
    for platform in SUPPORTED_PLATFORMS:
        modes: list[PublishModeRead] = []
        for mode in (ASSISTED_MODE, SERVER_MODE):
            capability = capability_for(platform, task.content_kind, mode)
            if capability is None:
                continue
            executable = mode == ASSISTED_MODE and capability.status == "SUPPORTED"
            reason = None
            if not executable:
                reason = (
                    "server_not_activated"
                    if mode == SERVER_MODE and capability.status == "SUPPORTED"
                    else capability.limitations
                )
            modes.append(
                PublishModeRead(
                    mode=mode,
                    status=capability.status,
                    executable=executable,
                    reason=reason,
                    evidence_url=capability.evidence_url,
                    limitations=capability.limitations,
                )
            )
        if not any(item.mode == ASSISTED_MODE for item in modes):
            modes.append(
                PublishModeRead(
                    mode=ASSISTED_MODE,
                    status="UNVERIFIED",
                    executable=False,
                    reason="未核实该平台的辅助发布路径",
                    evidence_url="",
                    limitations="",
                )
            )
        executable = any(item.executable for item in modes)
        targets.append(
            PublishPreviewTarget(
                platform=platform,
                content_kind=task.content_kind,
                payload=condensed_payload(task, platform),
                modes=modes,
                connection=PublishConnectionRead(
                    manual_available=True,
                    api_available=False,
                    qr_available=False,
                    api_reason=(
                        "服务端发布适配器尚未激活；需要平台应用资质、获批 scope "
                        "与账号授权"
                    ),
                    qr_reason=(
                        "扫码授权需要平台官方应用凭据、回调域名和 OAuth/扫码会话，"
                        "当前未配置"
                    ),
                    publish_url=_PLATFORM_PUBLISH_URLS.get(platform),
                ),
                blocked_reason=None if executable else "该平台当前没有可执行的发布路径",
            )
        )
    accounts = PublishingService(session).list_accounts(context.workspace_id)
    account_routes = []
    for account in accounts:
        decision = resolve_publish_route(
            session,
            workspace_id=context.workspace_id,
            account=account,
            content_kind=task.content_kind,
            visibility=visibility,
            ai_disclosure=ai_disclosure,
            allow_assisted=not (
                account.platform == "douyin" and task.content_kind == "short_video"
            ),
        )
        account_routes.append(
            AccountRouteRead(
                account_id=account.id,
                platform=account.platform,
                content_kind=task.content_kind,
                mode=decision.mode,
                executable=decision.executable,
                reason=decision.reason,
                runner_name=decision.runner_name,
                runner_online=decision.runner_online,
                fallback_reason=decision.fallback_reason,
            )
        )
    return PublishPreviewRead(
        task_id=task.id,
        content_kind=task.content_kind,
        approved_asset_ids=asset_ids,
        targets=targets,
        account_routes=account_routes,
        blocked_reason=overall,
    )


# --- variants --------------------------------------------------------------


@router.post(
    "/tasks/{task_id}/variants",
    response_model=VariantRead,
    status_code=status.HTTP_201_CREATED,
)
def create_variant(
    request: Request,
    task_id: str,
    data: VariantCreate,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> VariantRead:
    task = TaskRepository(session).get(task_id)
    if task is None or task.workspace_id not in workspace_ids_for(session, user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    resolve_workspace_context(session, user, task.workspace_id, {"owner", "editor"})
    service = PublishingService(session)
    try:
        variant = service.create_variant(
            task.workspace_id,
            task_id,
            platform=data.platform,
            content_kind=data.content_kind,
            payload=data.payload,
            asset_ids=data.asset_ids,
        )
        session.commit()
    except PublishingError as exc:
        session.rollback()
        raise _error(exc) from exc
    return VariantRead.model_validate(variant)


@router.get("/tasks/{task_id}/variants", response_model=list[VariantRead])
def list_variants(
    request: Request,
    task_id: str,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> list[VariantRead]:
    task = TaskRepository(session).get(task_id)
    if task is None or task.workspace_id not in workspace_ids_for(session, user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    variants = PublishingService(session).list_variants(task.workspace_id, task_id)
    return [VariantRead.model_validate(v) for v in variants]


# --- approvals -------------------------------------------------------------


@router.post(
    "/variants/{variant_id}/approvals",
    response_model=ApprovalRead,
    status_code=status.HTTP_201_CREATED,
)
def approve_variant(
    request: Request,
    variant_id: str,
    data: ApprovalCreate,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> ApprovalRead:
    service = PublishingService(session)
    try:
        approval = service.approve_variant(
            _workspace_id(session, user, request),
            variant_id,
            account_id=data.account_id,
            approved_by=user.id,
            visibility=data.visibility,
            ai_disclosure=data.ai_disclosure,
            scheduled_at=data.scheduled_at,
            schedule_timezone=data.schedule_timezone,
        )
        session.commit()
    except PublishingError as exc:
        session.rollback()
        raise _error(exc) from exc
    return ApprovalRead.model_validate(approval)


@router.get("/variants/{variant_id}/approvals", response_model=list[ApprovalRead])
def list_approvals(
    request: Request,
    variant_id: str,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> list[ApprovalRead]:
    service = PublishingService(session)
    variant = service.get_variant(_workspace_id(session, user, request), variant_id)
    if variant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Variant not found")
    approvals = service.list_approvals(variant.workspace_id, variant_id)
    return [ApprovalRead.model_validate(a) for a in approvals]


# --- capabilities ------------------------------------------------------------


@router.get("/platforms/capabilities")
def list_capabilities(
    request: Request,
    user: User = Depends(get_current_user),
) -> list[dict]:
    from app.services.publishing.capabilities import CAPABILITIES

    return [
        {
            **c.model_dump(),
            "executable": c.mode == "assisted" and c.status == "SUPPORTED",
            "disabled_reason": "server_not_activated"
            if c.mode == "server"
            else (None if c.status == "SUPPORTED" else c.limitations),
        }
        for c in CAPABILITIES
    ]


# --- publish plans and jobs -------------------------------------------------


@router.post(
    "/publish-plans",
    response_model=PlanResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_plan(
    request: Request,
    data: PlanCreate,
    background_tasks: BackgroundTasks,
    dry_run: bool = False,
    idempotency_key: str | None = Header(default=None),
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> PlanResponse:
    workspace_id = _workspace_id(session, user, request)
    if not idempotency_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key header is required",
        )
    task = TaskRepository(session).get(data.task_id)
    if task is None or task.workspace_id != workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")

    service = PlanService(session)
    try:
        plan, jobs, created = service.create_plan(
            workspace_id,
            data.task_id,
            idempotency_key=idempotency_key,
            targets=[t.model_dump() for t in data.targets],
            dry_run=dry_run,
        )
        session.commit()
    except PublishingError as exc:
        session.rollback()
        raise _error(exc) from exc

    if created and not plan.dry_run:
        if local_dispatch_enabled():
            background_tasks.add_task(_run_plan_dispatch, workspace_id)

    return PlanResponse(
        plan=PlanRead.model_validate(plan),
        jobs=[JobRead.model_validate(j) for j in jobs],
        created=created,
    )


@router.post(
    "/tasks/{task_id}/publish-bundle",
    response_model=PlanResponse,
    status_code=status.HTTP_201_CREATED,
)
def publish_bundle(
    request: Request,
    task_id: str,
    data: BundlePublishRequest,
    background_tasks: BackgroundTasks,
    idempotency_key: str | None = Header(default=None),
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> PlanResponse:
    """Create condensed variants, approvals and a multi-target plan atomically."""
    workspace_id = _workspace_id(session, user, request)
    if not idempotency_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key header is required",
        )
    task = TaskRepository(session).get(task_id)
    if task is None or task.workspace_id != workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    targets = [target.model_dump() for target in data.targets]
    service = PublishBundleService(session)
    try:
        plan, jobs, created = service.create(
            workspace_id=workspace_id,
            task=task,
            targets=targets,
            idempotency_key=idempotency_key,
            approved_by=user.id,
        )
        session.commit()
    except PublishingError as exc:
        session.rollback()
        raise _error(exc) from exc
    if created and local_dispatch_enabled():
        background_tasks.add_task(_run_plan_dispatch, workspace_id)
    return PlanResponse(
        plan=PlanRead.model_validate(plan),
        jobs=[JobRead.model_validate(job) for job in jobs],
        created=created,
    )


def _run_plan_dispatch(workspace_id: str) -> None:
    from app.core.database import SessionLocal

    with SessionLocal() as dispatch_session:
        dispatcher = Dispatcher(dispatch_session)
        dispatcher.tick(workspace_id)
        dispatch_session.commit()


@router.get("/publish-plans/{plan_id}", response_model=PlanResponse)
def get_plan(
    request: Request,
    plan_id: str,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> PlanResponse:
    service = PlanService(session)
    plan = service.get_plan(_workspace_id(session, user, request), plan_id)
    if plan is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found")
    service.refresh_plan_summary(plan)
    session.commit()
    from sqlalchemy import select

    from app.models.publish_hub import PublishJob

    jobs = list(session.execute(select(PublishJob).where(PublishJob.plan_id == plan.id)).scalars())
    return PlanResponse(
        plan=PlanRead.model_validate(plan),
        jobs=[JobRead.model_validate(j) for j in jobs],
        created=False,
    )


@router.delete("/publish-plans/{plan_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_finished_plan(
    request: Request,
    plan_id: str,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> None:
    """Hide a fully cancelled or verified published plan; retain audit rows."""
    from datetime import UTC, datetime

    from sqlalchemy import select

    from app.models.publish_hub import PublishJob

    plan = PlanService(session).get_plan(_workspace_id(session, user, request), plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Plan not found")
    jobs = list(session.scalars(select(PublishJob).where(PublishJob.plan_id == plan.id)))
    if not jobs or any(job.status not in {"CANCELLED", "PUBLISHED"} for job in jobs):
        raise HTTPException(
            status_code=409,
            detail="仅当计划下所有 Job 均已取消或已核验发布时才能从列表删除",
        )
    plan.deleted_at = datetime.now(UTC)
    # Free the original UI idempotency key. The confirmation page derives the
    # key from the task/content/targets, so re-confirming after a delete must
    # create a new intent instead of hitting a permanent idempotency conflict.
    plan.idempotency_key = tombstone_idempotency_key(plan)
    session.commit()


@router.post("/publish-plans/{plan_id}/repeat", response_model=PlanResponse)
def repeat_plan(
    request: Request,
    plan_id: str,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> PlanResponse:
    """Explicitly create one new Douyin publish intent from a finished plan."""
    from sqlalchemy import select

    from app.models.publish_hub import PublishJob
    from app.models.publishing import ContentVariant, PlatformAccount, PublishApproval

    workspace_id = _workspace_id(session, user, request)
    old = PlanService(session).get_plan(workspace_id, plan_id)
    if old is None:
        raise HTTPException(status_code=404, detail="Plan not found")
    old_jobs = list(session.scalars(select(PublishJob).where(PublishJob.plan_id == old.id)))
    if len(old_jobs) != 1 or old_jobs[0].status not in {"CANCELLED", "PUBLISHED"}:
        raise HTTPException(
            status_code=409,
            detail=(
                "只能对已取消或已完成的单目标计划再次发布；"
                "结果未知时先核查原作品"
            ),
        )
    old_job = old_jobs[0]
    account = session.get(PlatformAccount, old_job.account_id)
    variant = session.get(ContentVariant, old_job.variant_id)
    approval = session.get(PublishApproval, old_job.approval_id)
    if (
        account is None or variant is None or approval is None
        or account.platform != "douyin" or variant.content_kind != "short_video"
        or old_job.scheduled_at is not None
    ):
        raise HTTPException(status_code=409, detail="仅支持抖音视频立即发布计划再次发布")
    task = TaskRepository(session).get(old.task_id)
    if task is None or task.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail="Task not found")
    target = {
        "platform": "douyin",
        "account_id": account.id,
        "mode": "auto",
        "visibility": approval.visibility,
        "ai_disclosure": approval.ai_disclosure,
        "scheduled_at": None,
    }
    try:
        plan, jobs, created = PublishBundleService(session).create(
            workspace_id=workspace_id,
            task=task,
            targets=[target],
            idempotency_key=f"repeat:{old.id}",
            approved_by=user.id,
        )
        session.commit()
    except PublishingError as exc:
        session.rollback()
        raise _error(exc) from exc
    if created and local_dispatch_enabled():
        background_tasks.add_task(_run_plan_dispatch, workspace_id)
    return PlanResponse(
        plan=PlanRead.model_validate(plan),
        jobs=[JobRead.model_validate(job) for job in jobs],
        created=created,
    )


def _job_or_404(plan_service: PlanService, workspace_id: str, job_id: str):
    job = plan_service.get_job(workspace_id, job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return job


@router.post("/publish-jobs/{job_id}/cancel", response_model=JobRead)
def cancel_job(
    request: Request,
    job_id: str,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> JobRead:
    workspace_id = _workspace_id(session, user, request)
    job = _job_or_404(PlanService(session), workspace_id, job_id)
    try:
        JobService(session).cancel(job)
        session.commit()
    except JobError as exc:
        session.rollback()
        raise _job_error(exc) from exc
    return JobRead.model_validate(job)


@router.post("/publish-jobs/{job_id}/reschedule", response_model=JobRead)
def reschedule_job(
    request: Request,
    job_id: str,
    data: RescheduleRequest,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> JobRead:
    workspace_id = _workspace_id(session, user, request)
    job = _job_or_404(PlanService(session), workspace_id, job_id)
    try:
        JobService(session).reschedule(job, data.scheduled_at)
        session.commit()
    except JobError as exc:
        session.rollback()
        raise _job_error(exc) from exc
    return JobRead.model_validate(job)


@router.post("/publish-jobs/{job_id}/retry", response_model=JobRead)
def retry_job(
    request: Request,
    job_id: str,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> JobRead:
    workspace_id = _workspace_id(session, user, request)
    job = _job_or_404(PlanService(session), workspace_id, job_id)
    try:
        JobService(session).retry(job)
        session.commit()
    except JobError as exc:
        session.rollback()
        raise _job_error(exc) from exc
    if local_dispatch_enabled():
        background_tasks.add_task(_run_plan_dispatch, workspace_id)
    return JobRead.model_validate(job)


@router.post("/publish-jobs/{job_id}/manual-report", response_model=JobRead)
def manual_report_job(
    request: Request,
    job_id: str,
    data: ManualReportRequest,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> JobRead:
    workspace_id = _workspace_id(session, user, request)
    job = _job_or_404(PlanService(session), workspace_id, job_id)
    try:
        JobService(session).manual_report(job, data.external_post_id, data.external_url)
        session.commit()
    except JobError as exc:
        session.rollback()
        raise _job_error(exc) from exc
    return JobRead.model_validate(job)


@router.get("/publish-plans")
def list_plans(
    request: Request,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    limit: int = 20,
    offset: int = 0,
):
    from sqlalchemy import func, select

    from app.models.publish_hub import PublishJob, PublishPlan

    if not 1 <= limit <= 100 or offset < 0:
        raise HTTPException(status_code=422, detail="Invalid pagination")
    workspace = _workspace_id(session, user, request)
    query = select(PublishPlan).where(
        PublishPlan.workspace_id == workspace,
        PublishPlan.deleted_at.is_(None),
    )
    service = PlanService(session)
    plans = list(
        session.scalars(
            query.order_by(PublishPlan.created_at.desc()).offset(offset).limit(limit)
        )
    )
    # Keep the list badges derived from current job states, not a stale
    # "ready" written when the plan was first created. Include child Job IDs
    # so an operator who only has a Job ID can locate its plan.
    items = []
    for plan in plans:
        service.refresh_plan_summary(plan)
        jobs = list(
            session.scalars(
                select(PublishJob)
                .where(PublishJob.plan_id == plan.id)
                .order_by(PublishJob.created_at)
            )
        )
        item = PlanRead.model_validate(plan).model_dump()
        item["jobs"] = [
            {"id": job.id, "status": job.status, "mode": job.mode}
            for job in jobs
        ]
        items.append(item)
    session.commit()
    return {
        "items": items,
        "total": session.scalar(select(func.count()).select_from(query.subquery())),
    }
