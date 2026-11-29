"""Asset upload, listing, review and download routes."""

from pathlib import Path

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import WRITE_ROLES, get_current_user, get_media_user, resolve_workspace_context
from app.core.database import get_db
from app.models.asset import ContentAsset
from app.models.workspace import User
from app.schemas.assets import AssetRead, AssetReviewRequest
from app.schemas.workspace import WorkspaceContext
from app.services.assets import AssetError, AssetService

router = APIRouter()

ASSET_KINDS = {"image", "cover", "audio", "video"}


def _error(exc: AssetError) -> HTTPException:
    code = {
        "not_found": status.HTTP_404_NOT_FOUND,
        "invalid_asset": status.HTTP_422_UNPROCESSABLE_CONTENT,
        "asset_too_large": status.HTTP_413_CONTENT_TOO_LARGE,
        "missing_file": status.HTTP_404_NOT_FOUND,
    }.get(exc.code, status.HTTP_400_BAD_REQUEST)
    return HTTPException(status_code=code, detail=str(exc))


def _context(
    session: Session,
    user: User,
    workspace_id: str | None,
    *,
    write: bool,
) -> WorkspaceContext:
    allowed = WRITE_ROLES if write else {"owner", "editor", "viewer"}
    return resolve_workspace_context(session, user, workspace_id, allowed)


@router.post(
    "/{task_id}/assets",
    response_model=AssetRead,
    status_code=status.HTTP_201_CREATED,
)
def upload_asset(
    task_id: str,
    file: UploadFile = File(...),
    kind: str = Form(...),
    source: str = Form(default="uploaded"),
    license_note: str | None = Form(default=None),
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    workspace_id: str | None = Query(default=None),
) -> AssetRead:
    context = _context(session, user, workspace_id, write=True)
    if kind not in ASSET_KINDS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unsupported asset kind: {kind}",
        )
    filename = Path(file.filename or "").name or "upload.bin"
    data = file.file.read()
    try:
        asset = AssetService(session).upload(
            workspace_id=context.workspace_id,
            task_id=task_id,
            kind=kind,
            filename=filename,
            data=data,
            source=source,
            license_note=license_note,
        )
        session.commit()
    except AssetError as exc:
        session.rollback()
        raise _error(exc) from exc
    return AssetRead.model_validate(asset)


@router.get("/{task_id}/assets", response_model=list[AssetRead])
def list_assets(
    task_id: str,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    workspace_id: str | None = Query(default=None),
) -> list[AssetRead]:
    context = _context(session, user, workspace_id, write=False)
    try:
        assets = AssetService(session).list_assets(
            workspace_id=context.workspace_id, task_id=task_id
        )
    except AssetError as exc:
        raise _error(exc) from exc
    return [AssetRead.model_validate(asset) for asset in assets]


@router.post("/assets/{asset_id}/review", response_model=AssetRead)
def review_asset(
    asset_id: str,
    review: AssetReviewRequest,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    workspace_id: str | None = Query(default=None),
) -> AssetRead:
    context = _context(session, user, workspace_id, write=True)
    try:
        asset = AssetService(session).review(
            workspace_id=context.workspace_id,
            asset_id=asset_id,
            decision=review.decision,
            comment=review.comment,
        )
        session.commit()
    except AssetError as exc:
        session.rollback()
        raise _error(exc) from exc
    return AssetRead.model_validate(asset)


@router.get("/assets/{asset_id}/download")
def download_asset(
    asset_id: str,
    session: Session = Depends(get_db),
    user: User = Depends(get_media_user),
    workspace_id: str | None = Query(default=None),
) -> FileResponse:
    from app.api.deps import assert_task_access

    resource = session.get(ContentAsset, asset_id)
    if resource is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    assert_task_access(session, user, resource.workspace_id)
    context = _context(session, user, resource.workspace_id, write=False)
    try:
        path = AssetService(session).resolve_download(
            workspace_id=context.workspace_id, asset_id=asset_id
        )
        asset = session.get(ContentAsset, asset_id)
        assert asset is not None
    except AssetError as exc:
        raise _error(exc) from exc
    return FileResponse(
        path,
        media_type=asset.mime_type,
        headers={"Content-Disposition": f'inline; filename="{path.name}"'},
    )


@router.post("/assets/{asset_id}/download-token")
def download_token(
    asset_id: str,
    request: Request,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from sqlalchemy import select

    from app.api.deps import assert_task_access, get_bearer_token
    from app.core.security import hash_token
    from app.models.workspace import AuthSession
    from app.services.media_tokens import issue_token

    asset = session.get(ContentAsset, asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    assert_task_access(session, user, asset.workspace_id)
    row = session.scalar(
        select(AuthSession).where(AuthSession.token_hash == hash_token(get_bearer_token(request)))
    )
    path = request.url.path.rsplit("/", 1)[0] + "/download"
    return {"token": issue_token(row, path), "expires_in": 300}
