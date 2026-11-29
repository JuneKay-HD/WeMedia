"""Asset service: server-computed paths, trusted probing, hashing and review.

The client never supplies a storage path. Uploaded bytes are size-limited,
decoded via :mod:`app.services.asset_validation` and stored under the task's
output directory. Re-uploads of the same kind create a new revision instead of
mutating an approved record.
"""

from pathlib import Path
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.asset import ContentAsset
from app.models.task import ContentTask
from app.schemas.task import TaskStatus
from app.services.artifact_store import ArtifactStore
from app.services.asset_validation import (
    AssetValidationError,
    limit_for,
    probe_asset,
    sha256_file,
)


class AssetError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class AssetService:
    def __init__(self, session: Session, store: ArtifactStore | None = None) -> None:
        self.session = session
        self.store = store or ArtifactStore()

    def _task(self, task_id: str) -> ContentTask | None:
        return self.session.get(ContentTask, task_id)

    def _next_revision(self, task_id: str, kind: str) -> int:
        latest = self.session.scalar(
            select(func.max(ContentAsset.revision)).where(
                ContentAsset.task_id == task_id,
                ContentAsset.kind == kind,
            )
        )
        return (latest or 0) + 1

    def upload(
        self,
        *,
        workspace_id: str,
        task_id: str,
        kind: str,
        filename: str,
        data: bytes,
        source: str = "uploaded",
        license_note: str | None = None,
    ) -> ContentAsset:
        task = self._task(task_id)
        if task is None or task.workspace_id != workspace_id:
            raise AssetError("not_found", "Task not found in this workspace")

        try:
            probe = probe_asset(data, filename)
        except AssetValidationError as exc:
            raise AssetError("invalid_asset", str(exc)) from exc
        if len(data) > limit_for(probe.mime_type):
            raise AssetError(
                "asset_too_large",
                f"{filename} exceeds the size limit for {probe.mime_type}",
            )

        safe_name = Path(filename).name
        stored_path = self.store.path_for(task_id, f"asset-{uuid4().hex[:12]}-{safe_name}")
        stored_path.write_bytes(data)
        digest = sha256_file(stored_path)

        asset = ContentAsset(
            id=str(uuid4()),
            workspace_id=workspace_id,
            task_id=task_id,
            revision=self._next_revision(task_id, kind),
            kind=kind,
            path=str(stored_path),
            sha256=digest,
            mime_type=probe.mime_type,
            size_bytes=len(data),
            width=probe.width,
            height=probe.height,
            duration_seconds=probe.duration_seconds,
            audio_present=probe.audio_present,
            source=source,
            lifecycle="active",
            license_note=license_note,
            ai_metadata={},
            validation={
                "probe": {
                    "mime_type": probe.mime_type,
                    "filename": safe_name,
                }
            },
            review_status="pending",
            is_mock=False,
        )
        self.session.add(asset)
        self.session.flush()
        return asset

    def register_generated_video(
        self, task: ContentTask, *, actor_id: str | None = None
    ) -> ContentAsset:
        """Register the human-approved final video as a publishable asset.

        The workflow's final gate is the human review of ``task.video_asset``;
        without this row the publish preflight would see no approved video and
        block every short-video publication.
        """
        asset_meta = dict(task.video_asset or {})
        stored = asset_meta.get("path")
        if not stored:
            raise AssetError("missing_file", "Final video asset has no stored file")
        try:
            path = self.store.resolve_existing(stored)
        except FileNotFoundError as exc:
            raise AssetError("missing_file", "Final video file is missing") from exc
        digest = sha256_file(path)
        latest = self.session.scalar(
            select(ContentAsset)
            .where(
                ContentAsset.task_id == task.id,
                ContentAsset.kind == "video",
                ContentAsset.source == "generated",
            )
            .order_by(ContentAsset.revision.desc())
        )
        if (
            latest is not None
            and latest.sha256 == digest
            and latest.review_status == "approved"
            and latest.lifecycle == "active"
        ):
            return latest
        for previous in self.session.execute(
            select(ContentAsset).where(
                ContentAsset.task_id == task.id,
                ContentAsset.kind == "video",
                ContentAsset.source == "generated",
                ContentAsset.lifecycle == "active",
            )
        ).scalars():
            previous.lifecycle = "superseded"
        asset = ContentAsset(
            id=str(uuid4()),
            workspace_id=task.workspace_id or "",
            task_id=task.id,
            revision=self._next_revision(task.id, "video"),
            content_revision_id=task.content_revision_id,
            kind="video",
            path=str(path),
            sha256=digest,
            mime_type=str(asset_meta.get("mime_type") or "video/mp4"),
            size_bytes=int(asset_meta.get("size_bytes") or path.stat().st_size),
            width=asset_meta.get("width"),
            height=asset_meta.get("height"),
            duration_seconds=asset_meta.get("duration_seconds"),
            audio_present=bool(asset_meta.get("audio_attached", True)),
            source="generated",
            lifecycle="active",
            ai_metadata={
                "provider": asset_meta.get("provider"),
                "model": asset_meta.get("model"),
                "workflow": "final_review",
            },
            validation={
                "final_review": {
                    "approved_by": actor_id,
                    "audio_attached": bool(asset_meta.get("audio_attached", True)),
                }
            },
            review_status="approved",
            reviewed_hash=digest,
            is_mock=False,
        )
        self.session.add(asset)
        self.session.flush()
        return asset

    def list_assets(self, *, workspace_id: str, task_id: str) -> list[ContentAsset]:
        task = self._task(task_id)
        if task is None or task.workspace_id != workspace_id:
            raise AssetError("not_found", "Task not found in this workspace")
        return list(
            self.session.execute(
                select(ContentAsset)
                .where(
                    ContentAsset.workspace_id == workspace_id,
                    ContentAsset.task_id == task_id,
                )
                .order_by(ContentAsset.created_at)
            ).scalars()
        )

    def review(
        self,
        *,
        workspace_id: str,
        asset_id: str,
        decision: str,
        comment: str | None,
    ) -> ContentAsset:
        asset = self.session.get(ContentAsset, asset_id)
        if asset is None or asset.workspace_id != workspace_id:
            raise AssetError("not_found", "Asset not found in this workspace")
        if decision == "approve":
            asset.review_status = "approved"
            asset.reviewed_hash = asset.sha256
        else:
            asset.review_status = "rejected"
        if comment:
            metadata = dict(asset.validation)
            metadata["review_comment"] = comment
            asset.validation = metadata
        self.session.flush()

        # An image post waiting on assets becomes publishable once it has at
        # least one approved, non-mock image.
        if decision == "approve" and asset.kind == "image" and not asset.is_mock:
            task = self._task(asset.task_id)
            if task is not None and task.status == TaskStatus.WAITING_FOR_ASSETS.value:
                approved_image = self.session.scalar(
                    select(ContentAsset.id).where(
                        ContentAsset.task_id == task.id,
                        ContentAsset.kind == "image",
                        ContentAsset.review_status == "approved",
                        ContentAsset.is_mock.is_(False),
                        ContentAsset.lifecycle == "active",
                    )
                )
                if approved_image is not None:
                    task.status = TaskStatus.READY_TO_PUBLISH.value
                    task.current_node = "publish_ready"
                    self.session.add(task)
        self.session.flush()
        return asset

    def resolve_download(self, *, workspace_id: str, asset_id: str) -> Path:
        asset = self.session.get(ContentAsset, asset_id)
        if asset is None or asset.workspace_id != workspace_id:
            raise AssetError("not_found", "Asset not found in this workspace")
        try:
            return self.store.resolve_existing(asset.path)
        except FileNotFoundError as exc:
            raise AssetError("missing_file", "Asset file is missing") from exc
