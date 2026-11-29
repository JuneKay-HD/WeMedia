"""Verify an approved publish asset before handing bytes to any executor."""

import hashlib

from sqlalchemy.orm import Session

from app.models.asset import ContentAsset
from app.services.assets import AssetError, AssetService
from app.services.publishing.variants import PublishingError


def verified_asset_path(session: Session, workspace_id: str, asset_id: str):
    asset = session.get(ContentAsset, asset_id)
    if (
        asset is None
        or asset.workspace_id != workspace_id
        or asset.review_status != "approved"
        or asset.reviewed_hash != asset.sha256
        or asset.lifecycle != "active"
        or asset.is_mock
    ):
        raise PublishingError("asset_unavailable", "发布素材未通过审核或已失效")
    try:
        path = AssetService(session).resolve_download(
            workspace_id=workspace_id, asset_id=asset_id
        )
    except AssetError as exc:
        raise PublishingError("asset_unavailable", "已批准的发布素材文件缺失") from exc
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != asset.sha256:
        raise PublishingError("asset_unavailable", "发布素材校验失败，请重新审核")
    return asset, path
