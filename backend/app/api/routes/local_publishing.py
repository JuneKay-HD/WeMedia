"""Local publish runner registration, claim, report and asset delivery."""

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
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from app.api.deps import WRITE_ROLES, get_current_user, resolve_workspace_context
from app.core.database import SessionLocal, get_db
from app.core.runtime import local_dispatch_enabled
from app.models.local_publish import LocalPublishRunner
from app.models.publish_hub import PublishJob
from app.models.workspace import User
from app.schemas.publishing import (
    JobRead,
    LocalClaimRead,
    LocalReportRequest,
    LocalRunnerCreate,
    LocalRunnerRead,
    LocalRunnerRegistration,
)
from app.services.publishing.asset_verification import verified_asset_path
from app.services.publishing.jobs import JobError
from app.services.publishing.local_runner import (
    LocalRunnerError,
    LocalRunnerService,
    authenticate,
    is_online,
)
from app.services.publishing.plans import PlanService

router = APIRouter()


def _runner_read(runner: LocalPublishRunner) -> LocalRunnerRead:
    return LocalRunnerRead(
        id=runner.id,
        workspace_id=runner.workspace_id,
        name=runner.name,
        status=runner.status,
        online=is_online(runner),
        last_heartbeat_at=runner.last_heartbeat_at,
        capabilities=list(runner.capabilities or []),
        created_at=runner.created_at,
    )


def _error(exc: LocalRunnerError) -> HTTPException:
    code = {
        "duplicate_runner": status.HTTP_409_CONFLICT,
        "account_not_found": status.HTTP_404_NOT_FOUND,
        "account_inactive": status.HTTP_409_CONFLICT,
        "unsupported_form": status.HTTP_422_UNPROCESSABLE_CONTENT,
        "invalid_token": status.HTTP_401_UNAUTHORIZED,
        "expired_token": status.HTTP_401_UNAUTHORIZED,
        "runner_revoked": status.HTTP_401_UNAUTHORIZED,
        "lease_mismatch": status.HTTP_409_CONFLICT,
        "evidence_required": status.HTTP_422_UNPROCESSABLE_CONTENT,
        "ambiguous_result": status.HTTP_409_CONFLICT,
        "not_found": status.HTTP_404_NOT_FOUND,
        "not_local": status.HTTP_409_CONFLICT,
        "already_submitted": status.HTTP_409_CONFLICT,
    }.get(exc.code, status.HTTP_400_BAD_REQUEST)
    return HTTPException(status_code=code, detail=str(exc))


def get_local_runner(
    x_local_runner_token: str | None = Header(
        default=None, alias="X-Local-Runner-Token"
    ),
    session: Session = Depends(get_db),
) -> LocalPublishRunner:
    runner = authenticate(session, x_local_runner_token or "")
    if runner is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or revoked local runner token",
        )
    return runner


@router.post(
    "/local-runners",
    response_model=LocalRunnerRegistration,
    status_code=status.HTTP_201_CREATED,
)
def register_runner(
    request: Request,
    data: LocalRunnerCreate,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> LocalRunnerRegistration:
    context = resolve_workspace_context(
        session, user, request.query_params.get("workspace_id"), WRITE_ROLES
    )
    try:
        runner, token = LocalRunnerService(session).register(
            context.workspace_id,
            name=data.name,
            capabilities=[item.model_dump() for item in data.capabilities],
        )
        session.commit()
    except LocalRunnerError as exc:
        session.rollback()
        raise _error(exc) from exc
    read = _runner_read(runner)
    return LocalRunnerRegistration(**read.model_dump(), token=token)


@router.get("/local-runners", response_model=list[LocalRunnerRead])
def list_runners(
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> list[LocalRunnerRead]:
    context = resolve_workspace_context(
        session, user, request.query_params.get("workspace_id"), {"owner", "editor", "viewer"}
    )
    from sqlalchemy import select

    # Revoked runners stay in the table for audit and historical job links,
    # but are no longer offered as selectable/registerable publishers.
    runners = session.scalars(
        select(LocalPublishRunner)
        .where(
            LocalPublishRunner.workspace_id == context.workspace_id,
            LocalPublishRunner.status == "active",
        )
        .order_by(LocalPublishRunner.created_at)
    )
    return [_runner_read(runner) for runner in runners]


@router.post("/local-runners/heartbeat", response_model=LocalRunnerRead)
def heartbeat_self(
    runner: LocalPublishRunner = Depends(get_local_runner),
    session: Session = Depends(get_db),
) -> LocalRunnerRead:
    LocalRunnerService(session).heartbeat(runner)
    session.commit()
    return _runner_read(runner)


@router.post("/local-runners/{runner_id}/heartbeat", response_model=LocalRunnerRead)
def heartbeat(
    runner_id: str,
    runner: LocalPublishRunner = Depends(get_local_runner),
    session: Session = Depends(get_db),
) -> LocalRunnerRead:
    if runner.id != runner_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Runner mismatch")
    LocalRunnerService(session).heartbeat(runner)
    session.commit()
    return _runner_read(runner)


@router.post("/local-runners/{runner_id}/revoke", response_model=LocalRunnerRead)
def revoke_runner(
    request: Request,
    runner_id: str,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> LocalRunnerRead:
    context = resolve_workspace_context(
        session, user, request.query_params.get("workspace_id"), WRITE_ROLES
    )
    runner = session.get(LocalPublishRunner, runner_id)
    if runner is None or runner.workspace_id != context.workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Runner not found")
    LocalRunnerService(session).revoke(runner)
    session.commit()
    return _runner_read(runner)


@router.post("/local-runners/claim", response_model=LocalClaimRead | None)
def claim_job(
    runner: LocalPublishRunner = Depends(get_local_runner),
    session: Session = Depends(get_db),
):
    service = LocalRunnerService(session)
    try:
        claim = service.claim(runner)
        session.commit()
    except LocalRunnerError as exc:
        session.rollback()
        raise _error(exc) from exc
    if claim is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return LocalClaimRead(**claim)


@router.post("/local-runners/jobs/{job_id}/report", response_model=JobRead)
def report_job(
    job_id: str,
    data: LocalReportRequest,
    runner: LocalPublishRunner = Depends(get_local_runner),
    session: Session = Depends(get_db),
) -> JobRead:
    job = session.get(PublishJob, job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    try:
        LocalRunnerService(session).report(
            runner,
            job,
            lease_token=data.lease_token,
            status=data.status,
            external_post_id=data.external_post_id,
            external_url=data.external_url,
            evidence=data.evidence,
            error=data.error,
            report_id=data.report_id,
        )
        session.commit()
    except LocalRunnerError as exc:
        session.rollback()
        raise _error(exc) from exc
    except JobError as exc:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    return JobRead.model_validate(job)


@router.get("/local-runners/assets/{asset_id}")
def download_local_asset(
    asset_id: str,
    job_id: str = Query(...),
    token: str = Query(...),
    session: Session = Depends(get_db),
) -> FileResponse:
    service = LocalRunnerService(session)
    try:
        asset, _runner = service.verify_asset_token(
            token=token, job_id=job_id, asset_id=asset_id
        )
        _verified, path = verified_asset_path(
            session, _runner.workspace_id, asset.id
        )
    except LocalRunnerError as exc:
        raise _error(exc) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Asset unavailable"
        ) from exc
    return FileResponse(
        path,
        media_type=asset.mime_type,
        headers={"Content-Disposition": f'attachment; filename="{path.name}"'},
    )


def _dispatch(workspace_id: str) -> None:
    from app.services.publishing.dispatcher import Dispatcher

    with SessionLocal() as dispatch_session:
        Dispatcher(dispatch_session).tick(workspace_id)
        dispatch_session.commit()


@router.post("/publish-jobs/{job_id}/fallback-to-assisted", response_model=JobRead)
def fallback_to_assisted(
    request: Request,
    job_id: str,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> JobRead:
    context = resolve_workspace_context(
        session, user, request.query_params.get("workspace_id"), WRITE_ROLES
    )
    job = PlanService(session).get_job(context.workspace_id, job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    try:
        LocalRunnerService(session).fallback_to_assisted(job)
        session.commit()
    except LocalRunnerError as exc:
        session.rollback()
        raise _error(exc) from exc
    if local_dispatch_enabled():
        background_tasks.add_task(_dispatch, context.workspace_id)
    return JobRead.model_validate(job)
