from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import assert_task_access, get_current_user, get_media_user
from app.core.database import get_db
from app.models.workspace import User
from app.repositories.task_repository import TaskRepository
from app.services.artifact_store import ArtifactStore

router = APIRouter()


def _task_or_404(task_id: str, session: Session, user: User):
    task = TaskRepository(session).get(task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    assert_task_access(session, user, task.workspace_id)
    return task


def _artifact_response(asset: dict | None, path_key: str, store: ArtifactStore) -> FileResponse:
    if not asset or not asset.get(path_key):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Artifact is not ready")
    try:
        path = store.resolve_existing(asset[path_key])
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Artifact file is missing"
        ) from exc
    return FileResponse(
        path,
        media_type=asset.get("mime_type", "application/octet-stream"),
        headers={"Content-Disposition": f'inline; filename="{path.name}"'},
    )


@router.get("/{task_id}/audio")
def get_audio(
    task_id: str,
    session: Session = Depends(get_db),
    user: User = Depends(get_media_user),
) -> FileResponse:
    task = _task_or_404(task_id, session, user)
    return _artifact_response(task.audio_asset, "path", ArtifactStore())


@router.get("/{task_id}/video")
def get_video(
    task_id: str,
    session: Session = Depends(get_db),
    user: User = Depends(get_media_user),
) -> FileResponse:
    task = _task_or_404(task_id, session, user)
    return _artifact_response(task.video_asset, "path", ArtifactStore())


def _shot_for(task, shot_id: str) -> dict:
    for shot in task.shots or []:
        if str(shot.get("scene_id")) == shot_id:
            return shot
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shot not found")


@router.get("/{task_id}/shots/preview")
def get_silent_preview(
    task_id: str,
    session: Session = Depends(get_db),
    user: User = Depends(get_media_user),
) -> FileResponse:
    task = _task_or_404(task_id, session, user)
    asset = dict(task.video_source_asset or {})
    asset.setdefault("mime_type", "video/mp4")
    return _artifact_response(asset, "path", ArtifactStore())


@router.get("/{task_id}/shots/{shot_id}/image")
def get_shot_image(
    task_id: str,
    shot_id: str,
    session: Session = Depends(get_db),
    user: User = Depends(get_media_user),
) -> FileResponse:
    task = _task_or_404(task_id, session, user)
    shot = _shot_for(task, shot_id)
    image = dict(shot.get("image") or {})
    image.setdefault("mime_type", "image/png")
    return _artifact_response(image, "path", ArtifactStore())


@router.get("/{task_id}/shots/{shot_id}/clip")
def get_shot_clip(
    task_id: str,
    shot_id: str,
    session: Session = Depends(get_db),
    user: User = Depends(get_media_user),
) -> FileResponse:
    task = _task_or_404(task_id, session, user)
    shot = _shot_for(task, shot_id)
    clip = dict(shot.get("clip") or {})
    clip.setdefault("mime_type", "video/mp4")
    return _artifact_response(clip, "path", ArtifactStore())


@router.get("/{task_id}/subtitles")
def get_subtitles(
    task_id: str,
    session: Session = Depends(get_db),
    user: User = Depends(get_media_user),
) -> FileResponse:
    task = _task_or_404(task_id, session, user)
    asset = dict(task.audio_asset or {})
    asset["mime_type"] = "application/x-subrip"
    return _artifact_response(asset, "subtitle_path", ArtifactStore())


@router.post("/{task_id}/media-token")
def media_token(
    task_id: str,
    data: dict,
    request: Request,
    session: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from sqlalchemy import select

    from app.api.deps import get_bearer_token
    from app.core.security import hash_token
    from app.models.workspace import AuthSession
    from app.services.media_tokens import issue_token

    task = _task_or_404(task_id, session, user)
    kind = data.get("kind")
    base = request.url.path.rsplit("/", 1)[0]
    if kind in {"shot_image", "shot_clip"}:
        shot_id = str(data.get("shot_id") or "")
        _shot_for(task, shot_id)
        suffix = "image" if kind == "shot_image" else "clip"
        path = f"{base}/shots/{shot_id}/{suffix}"
    elif kind == "shots_preview":
        path = f"{base}/shots/preview"
    elif kind in {"audio", "video", "subtitles"}:
        path = f"{base}/{kind}"
    else:
        raise HTTPException(status_code=422, detail="Unknown media kind")
    row = session.scalar(
        select(AuthSession).where(AuthSession.token_hash == hash_token(get_bearer_token(request)))
    )
    return {"token": issue_token(row, path), "expires_in": 300}
