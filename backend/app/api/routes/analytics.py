"""Analytics import/read routes and insight reports."""

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, resolve_workspace_context
from app.core.database import get_db
from app.models.analytics import ImportBatch
from app.models.workspace import User
from app.schemas.analytics import (
    AnalyticsFilter,
    FeedbackRequest,
    ImportConfirmResponse,
    ImportPreviewRead,
    ImportPreviewResponse,
    ImportRevertResponse,
    OverviewResponse,
    PreferenceUpdate,
    ReportRead,
)
from app.services.analytics import AnalyticsError, AnalyticsService
from app.services.insights import InsightError, InsightService

router = APIRouter()


def _workspace_id(session: Session, user: User, request: Request) -> str:
    roles = (
        {"owner", "editor"}
        if request.method not in {"GET", "HEAD"}
        else {"owner", "editor", "viewer"}
    )
    return resolve_workspace_context(
        session, user, request.query_params.get("workspace_id"), roles
    ).workspace_id


def _analytics_error(exc: AnalyticsError) -> HTTPException:
    code = {
        "duplicate_file": status.HTTP_409_CONFLICT,
        "not_found": status.HTTP_404_NOT_FOUND,
        "reverted": status.HTTP_409_CONFLICT,
        "not_confirmed": status.HTTP_409_CONFLICT,
    }.get(exc.code, status.HTTP_400_BAD_REQUEST)
    return HTTPException(status_code=code, detail=str(exc))


@router.post("/analytics/imports/preview", response_model=ImportPreviewResponse)
async def preview_import(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> ImportPreviewResponse:
    content = await file.read(10 * 1024 * 1024)
    service = AnalyticsService(session)
    try:
        batch = service.preview_import(
            _workspace_id(session, user, request),
            user.id,
            filename=file.filename or "upload.csv",
            content=content,
        )
        session.commit()
    except AnalyticsError as exc:
        session.rollback()
        raise _analytics_error(exc) from exc
    return ImportPreviewResponse(
        batch=ImportPreviewRead.model_validate(batch),
        sample_rows=batch.mapping["rows"][:10],
    )


@router.post("/analytics/imports/{batch_id}/confirm", response_model=ImportConfirmResponse)
def confirm_import(
    request: Request,
    batch_id: str,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> ImportConfirmResponse:
    service = AnalyticsService(session)
    try:
        inserted = service.confirm_import(_workspace_id(session, user, request), batch_id)
        session.commit()
    except AnalyticsError as exc:
        session.rollback()
        raise _analytics_error(exc) from exc
    batch = session.get(ImportBatch, batch_id)
    return ImportConfirmResponse(batch_id=batch_id, inserted=inserted, warnings=batch.warnings)


@router.post("/analytics/imports/{batch_id}/revert", response_model=ImportRevertResponse)
def revert_import(
    request: Request,
    batch_id: str,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> ImportRevertResponse:
    service = AnalyticsService(session)
    try:
        reverted = service.revert_import(_workspace_id(session, user, request), batch_id)
        session.commit()
    except AnalyticsError as exc:
        session.rollback()
        raise _analytics_error(exc) from exc
    return ImportRevertResponse(batch_id=batch_id, reverted=reverted)


@router.get("/analytics/overview", response_model=OverviewResponse)
def overview(
    request: Request,
    filters: AnalyticsFilter = Depends(),
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> OverviewResponse:
    data = AnalyticsService(session).overview(
        _workspace_id(session, user, request), filters=filters
    )
    return OverviewResponse(**data)


@router.get("/analytics/audiences")
def audiences(
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> dict:
    from sqlalchemy import select

    from app.models.analytics import AudienceSnapshot

    snapshots = list(
        session.execute(
            select(AudienceSnapshot).where(
                AudienceSnapshot.workspace_id == _workspace_id(session, user, request)
            )
        ).scalars()
    )
    if not snapshots:
        return {
            "available": False,
            "reason": "暂无受众画像快照；请从平台后台导入聚合画像数据。",
            "snapshots": [],
        }
    return {
        "available": True,
        "reason": None,
        "snapshots": [
            {
                "account_id": s.account_id,
                "external_post_id": s.external_post_id,
                "granularity": s.granularity,
                "observed_at": s.observed_at.isoformat(),
                "demographics": s.demographics,
                "sample_size": s.sample_size,
            }
            for s in snapshots
        ],
    }


# --- insights -----------------------------------------------------------------


@router.get("/insights/preferences")
def get_preferences(
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> dict:
    return InsightService(session).get_preferences(_workspace_id(session, user, request))


@router.put("/insights/preferences/{key}")
def set_preference(
    request: Request,
    key: str,
    data: PreferenceUpdate,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> dict:
    preference = InsightService(session).set_preference(
        _workspace_id(session, user, request), user.id, key, data.value
    )
    session.commit()
    return {"key": preference.key, "value": preference.value}


@router.post("/insights/reports", response_model=ReportRead, status_code=201)
def generate_report(
    request: Request,
    filters: AnalyticsFilter = Depends(),
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> ReportRead:
    report = InsightService(session).generate_report(
        _workspace_id(session, user, request), user.id, filters=filters
    )
    session.commit()
    return ReportRead.model_validate(report)


@router.get("/insights/reports", response_model=list[ReportRead])
def list_reports(
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> list[ReportRead]:
    reports = InsightService(session).list_reports(_workspace_id(session, user, request))
    return [ReportRead.model_validate(r) for r in reports]


@router.post("/insights/reports/{report_id}/suggestions/{suggestion_id}/feedback")
def submit_feedback(
    request: Request,
    report_id: str,
    suggestion_id: str,
    data: FeedbackRequest,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> dict:
    try:
        suggestion = InsightService(session).submit_feedback(
            _workspace_id(session, user, request),
            report_id,
            suggestion_id,
            data.decision,
            data.modified_text,
        )
        session.commit()
    except InsightError as exc:
        session.rollback()
        code = (
            status.HTTP_404_NOT_FOUND
            if exc.code in {"not_found", "suggestion_not_found"}
            else status.HTTP_400_BAD_REQUEST
        )
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    return suggestion


@router.get("/insights/adopted")
def adopted_insights(
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> list[dict]:
    return InsightService(session).adopted_insights(_workspace_id(session, user, request))
