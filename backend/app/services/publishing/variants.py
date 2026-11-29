"""Deterministic services for platform accounts, content variants, approvals.

Rules enforced here (never in agents/LLM):

- A variant with an active approval is frozen: payload/assets cannot change.
  Editing always creates a new revision; creating a new revision supersedes
  prior approvals for the same task/platform/content_kind.
- approval_hash binds variant payload_hash + referenced asset sha256s +
  account + visibility + AI disclosure + schedule. Any change requires a new
  approval.
- Credentials are only stored encrypted via CredentialVault and never
  returned by read APIs.
"""

import hashlib
import json
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.credentials import CredentialVault
from app.models.asset import ContentAsset
from app.models.publishing import ContentVariant, PlatformAccount, PublishApproval


class PublishingError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def utc_now() -> datetime:
    return datetime.now(UTC)


def _canonical(data: object) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _canonical_datetime(value: datetime | None) -> str | None:
    """UTC-normalized, timezone-suffix-free form; survives a DB round-trip.

    ``isoformat()`` renders ``Z`` for a Pydantic-parsed value but ``+00:00``
    for the same instant loaded back from SQLite, which would break approval
    integrity hashes for scheduled publishes.
    """
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")


def hash_payload(payload: dict, asset_hashes: list[str]) -> str:
    return hashlib.sha256(
        _canonical({"payload": payload, "assets": asset_hashes}).encode("utf-8")
    ).hexdigest()


class PublishingService:
    def __init__(self, session: Session, vault: CredentialVault | None = None) -> None:
        self.session = session
        self._vault = vault

    # --- platform accounts -------------------------------------------------

    def create_account(
        self,
        workspace_id: str,
        *,
        platform: str,
        external_account_id: str,
        nickname: str,
        auth_type: str,
        credential: str | None = None,
        scopes: list[str] | None = None,
        expires_at: datetime | None = None,
    ) -> PlatformAccount:
        existing = self.session.execute(
            select(PlatformAccount).where(
                PlatformAccount.workspace_id == workspace_id,
                PlatformAccount.platform == platform,
                PlatformAccount.external_account_id == external_account_id,
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise PublishingError("duplicate_account", "Account already registered")

        encrypted: str | None = None
        key_id: str | None = None
        if credential:
            vault = self._vault or CredentialVault()
            encrypted = vault.encrypt(credential)
            key_id = "k0"

        account = PlatformAccount(
            id=str(uuid4()),
            workspace_id=workspace_id,
            platform=platform,
            external_account_id=external_account_id,
            nickname=nickname,
            auth_type=auth_type,
            encrypted_credentials=encrypted,
            credentials_key_id=key_id,
            scopes=list(scopes or []),
            expires_at=expires_at,
            status="active",
        )
        self.session.add(account)
        self.session.flush()
        return account

    def list_accounts(self, workspace_id: str) -> list[PlatformAccount]:
        return list(
            self.session.execute(
                select(PlatformAccount)
                .where(PlatformAccount.workspace_id == workspace_id)
                .order_by(PlatformAccount.created_at)
            ).scalars()
        )

    # --- variants ----------------------------------------------------------

    def _latest_variant(
        self, task_id: str, platform: str, content_kind: str
    ) -> ContentVariant | None:
        return self.session.execute(
            select(ContentVariant)
            .where(
                ContentVariant.task_id == task_id,
                ContentVariant.platform == platform,
                ContentVariant.content_kind == content_kind,
            )
            .order_by(ContentVariant.revision.desc())
        ).scalars().first()

    def _asset_hashes(self, workspace_id: str, asset_ids: list[str]) -> list[str]:
        hashes: list[str] = []
        for asset_id in asset_ids:
            asset = self.session.get(ContentAsset, asset_id)
            if asset is None or asset.workspace_id != workspace_id:
                raise PublishingError("asset_not_found", f"Asset {asset_id} not found")
            if asset.review_status != "approved":
                raise PublishingError(
                    "asset_not_approved", f"Asset {asset_id} is not approved for publishing"
                )
            if asset.is_mock:
                raise PublishingError(
                    "mock_asset_blocked", f"Asset {asset_id} is a mock placeholder"
                )
            hashes.append(asset.sha256)
        return hashes

    def create_variant(
        self,
        workspace_id: str,
        task_id: str,
        *,
        platform: str,
        content_kind: str,
        payload: dict,
        asset_ids: list[str],
    ) -> ContentVariant:
        latest = self._latest_variant(task_id, platform, content_kind)
        if latest is not None and latest.workspace_id != workspace_id:
            raise PublishingError("forbidden", "Variant belongs to another workspace")
        if latest is not None and latest.status == "frozen":
            # A frozen revision exists: edits happen on a new revision and the
            # old approvals for this task/platform/kind are superseded.
            self._supersede_approvals(latest)
        asset_hashes = self._asset_hashes(workspace_id, asset_ids)
        variant = ContentVariant(
            id=str(uuid4()),
            workspace_id=workspace_id,
            task_id=task_id,
            platform=platform,
            content_kind=content_kind,
            revision=(latest.revision + 1) if latest else 1,
            payload=payload,
            asset_ids=list(asset_ids),
            payload_hash=hash_payload(payload, asset_hashes),
            status="draft",
        )
        self.session.add(variant)
        self.session.flush()
        return variant

    def list_variants(self, workspace_id: str, task_id: str) -> list[ContentVariant]:
        return list(
            self.session.execute(
                select(ContentVariant)
                .where(
                    ContentVariant.workspace_id == workspace_id,
                    ContentVariant.task_id == task_id,
                )
                .order_by(ContentVariant.platform, ContentVariant.revision)
            ).scalars()
        )

    def get_variant(self, workspace_id: str, variant_id: str) -> ContentVariant | None:
        variant = self.session.get(ContentVariant, variant_id)
        if variant is None or variant.workspace_id != workspace_id:
            return None
        return variant

    def _supersede_approvals(self, variant: ContentVariant) -> None:
        approvals = self.session.execute(
            select(PublishApproval).where(
                PublishApproval.variant_id == variant.id,
                PublishApproval.status == "active",
            )
        ).scalars()
        for approval in approvals:
            approval.status = "superseded"
        self.session.flush()

    # --- approvals ---------------------------------------------------------

    @staticmethod
    def compute_approval_hash(
        variant: ContentVariant,
        account_id: str,
        visibility: str,
        ai_disclosure: bool,
        scheduled_at: datetime | None,
        schedule_timezone: str | None,
    ) -> str:
        return hashlib.sha256(
            _canonical(
                {
                    "variant_id": variant.id,
                    "payload_hash": variant.payload_hash,
                    "asset_ids": sorted(variant.asset_ids),
                    "account_id": account_id,
                    "visibility": visibility,
                    "ai_disclosure": ai_disclosure,
                    "scheduled_at": _canonical_datetime(scheduled_at),
                    "schedule_timezone": schedule_timezone,
                }
            ).encode("utf-8")
        ).hexdigest()

    def approve_variant(
        self,
        workspace_id: str,
        variant_id: str,
        *,
        account_id: str,
        approved_by: str,
        visibility: str = "public",
        ai_disclosure: bool = False,
        scheduled_at: datetime | None = None,
        schedule_timezone: str | None = None,
    ) -> PublishApproval:
        variant = self.get_variant(workspace_id, variant_id)
        if variant is None:
            raise PublishingError("not_found", "Variant not found")
        account = self.session.get(PlatformAccount, account_id)
        if account is None or account.workspace_id != workspace_id:
            raise PublishingError("account_not_found", "Account not found")
        if account.status != "active":
            raise PublishingError("account_inactive", "Account is not active")
        if account.platform != variant.platform:
            raise PublishingError(
                "platform_mismatch", "Account platform does not match variant platform"
            )

        approval_hash = self.compute_approval_hash(
            variant, account_id, visibility, ai_disclosure, scheduled_at, schedule_timezone
        )
        approval = PublishApproval(
            id=str(uuid4()),
            workspace_id=workspace_id,
            variant_id=variant.id,
            account_id=account_id,
            approval_hash=approval_hash,
            visibility=visibility,
            ai_disclosure=ai_disclosure,
            scheduled_at=scheduled_at,
            schedule_timezone=schedule_timezone,
            approved_by=approved_by,
            status="active",
        )
        # Approving freezes this revision and supersedes older active approvals
        # for the same task/platform/kind.
        variant.status = "frozen"
        others = self.session.execute(
            select(PublishApproval)
            .join(ContentVariant, PublishApproval.variant_id == ContentVariant.id)
            .where(
                ContentVariant.task_id == variant.task_id,
                ContentVariant.platform == variant.platform,
                ContentVariant.content_kind == variant.content_kind,
                PublishApproval.status == "active",
                PublishApproval.id != approval.id,
            )
        ).scalars()
        for old in others:
            old.status = "superseded"
        self.session.add(approval)
        self.session.flush()
        return approval

    def verify_approval_integrity(self, approval: PublishApproval) -> bool:
        """Recompute the hash; used by the publish hub before dispatch."""
        variant = self.session.get(ContentVariant, approval.variant_id)
        if variant is None:
            return False
        expected = self.compute_approval_hash(
            variant,
            approval.account_id,
            approval.visibility,
            approval.ai_disclosure,
            approval.scheduled_at,
            approval.schedule_timezone,
        )
        return expected == approval.approval_hash

    def list_approvals(self, workspace_id: str, variant_id: str) -> list[PublishApproval]:
        return list(
            self.session.execute(
                select(PublishApproval)
                .where(
                    PublishApproval.workspace_id == workspace_id,
                    PublishApproval.variant_id == variant_id,
                )
                .order_by(PublishApproval.approved_at)
            ).scalars()
        )
