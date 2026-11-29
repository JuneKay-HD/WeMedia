"""Schemas for platform accounts, immutable variants and publish approvals."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SUPPORTED_PLATFORMS = (
    "xiaohongshu",
    "weibo",
    "douyin",
    "zhihu",
    "bilibili",
    "kuaishou",
)


class PlatformAccountCreate(BaseModel):
    platform: str = Field(pattern="^(xiaohongshu|weibo|douyin|zhihu|bilibili|kuaishou)$")
    external_account_id: str = Field(min_length=1, max_length=200)
    nickname: str = Field(min_length=1, max_length=200)
    auth_type: str = Field(pattern="^(oauth|manual|signature)$")
    # Plaintext credential (e.g. access token or signed cookie). Stored only
    # encrypted; never echoed back. Omit for assisted/manual accounts.
    credential: str | None = Field(default=None, max_length=4000)
    scopes: list[str] = Field(default_factory=list)
    expires_at: datetime | None = None


class PlatformAccountRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workspace_id: str
    platform: str
    external_account_id: str
    nickname: str
    auth_type: str
    scopes: list[str]
    expires_at: datetime | None
    status: str
    created_at: datetime
    has_credential: bool


class VariantCreate(BaseModel):
    platform: str = Field(pattern="^(xiaohongshu|weibo|douyin|zhihu|bilibili|kuaishou)$")
    content_kind: str = Field(pattern="^(article|image_post|short_video)$")
    payload: dict = Field(default_factory=dict)
    asset_ids: list[str] = Field(default_factory=list)


class VariantRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    task_id: str
    platform: str
    content_kind: str
    revision: int
    payload: dict
    asset_ids: list[str]
    payload_hash: str
    status: str
    created_at: datetime


class ApprovalCreate(BaseModel):
    account_id: str = Field(min_length=1, max_length=36)
    visibility: str = Field(default="public", pattern="^(public|unlisted|private)$")
    ai_disclosure: bool = False
    scheduled_at: datetime | None = None
    schedule_timezone: str | None = Field(default=None, max_length=64)


class ApprovalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    variant_id: str
    account_id: str
    approval_hash: str
    visibility: str
    ai_disclosure: bool
    scheduled_at: datetime | None
    schedule_timezone: str | None
    approved_by: str
    approved_at: datetime
    expires_at: datetime | None
    status: str


class PlanTargetSpec(BaseModel):
    variant_id: str = Field(min_length=1, max_length=36)
    account_id: str = Field(min_length=1, max_length=36)
    # The publish plan must bind the exact approval that froze this variant
    # for this account. Approval is a separate, explicit human step.
    approval_id: str = Field(min_length=1, max_length=36)
    mode: str = Field(default="server", pattern="^(server|assisted)$")
    scheduled_at: datetime | None = None


class PlanCreate(BaseModel):
    task_id: str = Field(min_length=1, max_length=36)
    targets: list[PlanTargetSpec] = Field(min_length=1)


class JobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    plan_id: str
    variant_id: str
    account_id: str
    publish_action: str
    mode: str
    status: str
    scheduled_at: datetime | None
    attempt_count: int
    next_attempt_at: datetime | None
    external_post_id: str | None
    last_error: str | None
    blocked_reason: str | None
    created_at: datetime
    updated_at: datetime


class PlanRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    task_id: str
    idempotency_key: str
    spec_fingerprint: str
    status: str
    dry_run: bool
    summary: dict
    created_at: datetime


class PlanResponse(BaseModel):
    plan: PlanRead
    jobs: list[JobRead]
    created: bool


class PublishModeRead(BaseModel):
    mode: str
    status: str
    executable: bool
    reason: str | None = None
    evidence_url: str
    limitations: str = ""


class PublishConnectionRead(BaseModel):
    manual_available: bool = True
    api_available: bool = False
    qr_available: bool = False
    api_reason: str | None = None
    qr_reason: str | None = None
    publish_url: str | None = None


class PublishPreviewTarget(BaseModel):
    platform: str
    content_kind: str
    payload: dict
    modes: list[PublishModeRead]
    connection: PublishConnectionRead
    blocked_reason: str | None = None


class AccountRouteRead(BaseModel):
    account_id: str
    platform: str
    content_kind: str
    mode: str
    executable: bool
    reason: str = ""
    runner_name: str | None = None
    # Registered runner exists but its heartbeat is stale; the target is
    # still queued as local_browser and waits for the runner to come online.
    runner_online: bool = False
    # Present only when a local target was resolved to assisted.
    fallback_reason: str = ""


class PublishPreviewRead(BaseModel):
    task_id: str
    content_kind: str
    approved_asset_ids: list[str]
    targets: list[PublishPreviewTarget]
    # Route chosen per account; local_browser is only executable when an
    # online runner has explicitly registered this account/content kind.
    account_routes: list[AccountRouteRead] = Field(default_factory=list)
    # Overall blocker shared by every target (e.g. missing approved video).
    blocked_reason: str | None = None


class BundleTarget(BaseModel):
    platform: str = Field(pattern="^(xiaohongshu|weibo|douyin|zhihu|bilibili|kuaishou)$")
    account_id: str = Field(min_length=1, max_length=36)
    # auto resolves server -> local_browser -> assisted at confirmation time.
    mode: str = Field(
        default="auto", pattern="^(auto|server|local_browser|assisted)$"
    )
    visibility: str = Field(default="public", pattern="^(public|unlisted|private)$")
    ai_disclosure: bool = False
    scheduled_at: datetime | None = None


class BundlePublishRequest(BaseModel):
    targets: list[BundleTarget] = Field(min_length=1, max_length=6)


class LocalRunnerCapability(BaseModel):
    platform: str = Field(pattern="^(xiaohongshu|weibo|douyin|zhihu|bilibili|kuaishou)$")
    content_kind: str = Field(pattern="^(article|image_post|short_video)$")
    external_account_id: str = Field(min_length=1, max_length=200)
    verified_at: datetime | None = None
    evidence: str | None = Field(default=None, max_length=1000)


class LocalRunnerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    capabilities: list[LocalRunnerCapability] = Field(min_length=1, max_length=50)


class LocalRunnerRead(BaseModel):
    id: str
    workspace_id: str
    name: str
    status: str
    online: bool
    last_heartbeat_at: datetime | None
    capabilities: list[dict]
    created_at: datetime


class LocalRunnerRegistration(LocalRunnerRead):
    # Returned once at registration; only the hash is stored.
    token: str


class LocalClaimAsset(BaseModel):
    asset_id: str
    kind: str
    filename: str
    sha256: str
    size_bytes: int
    download_url: str


class LocalClaimRead(BaseModel):
    job_id: str
    plan_id: str
    attempt_id: str
    lease_token: str
    platform: str
    content_kind: str
    account: dict
    payload: dict
    assets: list[LocalClaimAsset]
    visibility: str
    ai_disclosure: bool
    scheduled_at: datetime | None
    publish_url: str | None
    instructions: str


class LocalReportRequest(BaseModel):
    lease_token: str = Field(min_length=1, max_length=64)
    status: Literal[
        "SUBMITTING",
        "SUBMITTED",
        "PROCESSING",
        "PUBLISHED",
        "RECONCILING",
        "AUTH_REQUIRED",
        "NEEDS_MANUAL_ACTION",
        "FAILED",
    ]
    external_post_id: str | None = Field(default=None, max_length=200)
    external_url: str | None = Field(default=None, max_length=1000)
    evidence: dict = Field(default_factory=dict)
    error: str | None = Field(default=None, max_length=1000)
    report_id: str | None = Field(default=None, max_length=100)


class RescheduleRequest(BaseModel):
    scheduled_at: datetime | None = None


class ManualReportRequest(BaseModel):
    external_post_id: str = Field(min_length=1, max_length=200)
    external_url: str | None = Field(default=None, max_length=1000)
