"""Local publish runner protocol.

The runner executes on the creator's desktop with their own visible browser
session. The server only:
- registers a runner token (hash stored),
- tracks heartbeat and the account/content-kind bindings the runner verified,
- leases one local_browser job at a time,
- accepts sanitized reports and records evidence.

Cookies, passwords, verification codes and browser storage never reach this
service. A runner cannot claim another workspace's job.
"""

import hashlib
import hmac
import json
import secrets
import time
from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import hash_token
from app.models.asset import ContentAsset
from app.models.local_publish import LocalPublishRunner
from app.models.publish_hub import PublishAttempt, PublishJob
from app.models.publishing import ContentVariant, PlatformAccount
from app.services.publishing.asset_verification import verified_asset_path
from app.services.publishing.jobs import (
    JobError,
    JobService,
    request_digest,
    utc_now,
)
from app.services.publishing.preflight import preflight_target
from app.services.publishing.reconciliation import PublishedPostService
from app.services.publishing.routing import (
    LOCAL_BROWSER_MODE,
    LOCAL_SUPPORTED_FORMS,
    ONLINE_WINDOW_SECONDS,
    local_route_block_reason,
    runner_supports,
)
from app.services.publishing.variants import PublishingError

ASSET_TOKEN_SECONDS = 600
# The desktop CLI may run for several minutes (browser launch, upload). A
# short dispatcher lease would let recovery mark SUBMITTING as RECONCILING
# while the upload is still alive, so local claims get a longer fence.
LOCAL_LEASE_SECONDS = 1800
IN_FLIGHT_STATUSES = {
    "VALIDATING",
    "UPLOADING",
    "SUBMITTING",
    "SUBMITTED",
    "PROCESSING",
    "RECONCILING",
}
FALLBACK_ALLOWED = {
    "QUEUED",
    "VALIDATING",
    "AUTH_REQUIRED",
    "NEEDS_MANUAL_ACTION",
    "BLOCKED",
    "FAILED",
}
_SENSITIVE_KEYS = (
    "cookie",
    "token",
    "password",
    "secret",
    "authorization",
    "session",
    "verification",
)

PLATFORM_PUBLISH_URLS = {
    "bilibili": "https://member.bilibili.com/platform/upload/video/frame",
    "douyin": "https://creator.douyin.com/creator-micro/content/upload",
    "xiaohongshu": "https://creator.xiaohongshu.com/publish/publish",
    "weibo": "https://weibo.com/",
    "zhihu": "https://zhuanlan.zhihu.com/write",
    "kuaishou": "https://cp.kuaishou.com/article/publish/video",
}


class LocalRunnerError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _sanitize(value, *, depth: int = 0):
    if depth > 4:
        return None
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if any(marker in lowered for marker in _SENSITIVE_KEYS):
                continue
            result[str(key)[:120]] = _sanitize(item, depth=depth + 1)
        return result
    if isinstance(value, list):
        return [_sanitize(item, depth=depth + 1) for item in value[:50]]
    if isinstance(value, str):
        return value[:1000]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:200]


def sanitize_evidence(evidence: dict | None) -> dict:
    return _sanitize(evidence or {}) or {}


def is_online(runner: LocalPublishRunner, *, now: datetime | None = None) -> bool:
    if runner.status != "active" or runner.last_heartbeat_at is None:
        return False
    moment = now or utc_now()
    heartbeat = runner.last_heartbeat_at
    if heartbeat.tzinfo is None:
        heartbeat = heartbeat.replace(tzinfo=UTC)
    return heartbeat >= moment - timedelta(seconds=ONLINE_WINDOW_SECONDS)


def authenticate(session: Session, token: str) -> LocalPublishRunner | None:
    if not token:
        return None
    runner = session.scalar(
        select(LocalPublishRunner).where(
            LocalPublishRunner.token_hash == hash_token(token),
            LocalPublishRunner.status == "active",
        )
    )
    return runner


class LocalRunnerService:
    def __init__(self, session: Session) -> None:
        self.session = session

    # --- registration ------------------------------------------------------
    def register(
        self, workspace_id: str, *, name: str, capabilities: list[dict]
    ) -> tuple[LocalPublishRunner, str]:
        if self.session.scalar(
            select(LocalPublishRunner.id).where(
                LocalPublishRunner.workspace_id == workspace_id,
                LocalPublishRunner.name == name,
            )
        ):
            raise LocalRunnerError("duplicate_runner", "同名本机发布器已存在")
        normalized = []
        for capability in capabilities:
            if (
                capability["platform"],
                capability["content_kind"],
            ) not in LOCAL_SUPPORTED_FORMS:
                raise LocalRunnerError(
                    "unsupported_form",
                    f"{capability['platform']}/{capability['content_kind']} "
                    "尚无固定版本本机适配器",
                )
            account = self.session.scalar(
                select(PlatformAccount).where(
                    PlatformAccount.workspace_id == workspace_id,
                    PlatformAccount.platform == capability["platform"],
                    PlatformAccount.external_account_id
                    == capability["external_account_id"],
                )
            )
            if account is None:
                raise LocalRunnerError(
                    "account_not_found",
                    f"账号 {capability['platform']}/{capability['external_account_id']} 不存在",
                )
            if account.status != "active":
                raise LocalRunnerError("account_inactive", "绑定账号未激活")
            verified_at = capability.get("verified_at")
            if isinstance(verified_at, datetime):
                verified_at = verified_at.isoformat()
            normalized.append(
                {
                    "platform": capability["platform"],
                    "content_kind": capability["content_kind"],
                    "external_account_id": capability["external_account_id"],
                    "verified_at": verified_at,
                    "evidence": capability.get("evidence"),
                }
            )
        token = secrets.token_urlsafe(32)
        runner = LocalPublishRunner(
            id=str(uuid4()),
            workspace_id=workspace_id,
            name=name,
            token_hash=hash_token(token),
            status="active",
            last_heartbeat_at=utc_now(),
            capabilities=normalized,
        )
        self.session.add(runner)
        self.session.flush()
        return runner, token

    def heartbeat(self, runner: LocalPublishRunner) -> None:
        runner.last_heartbeat_at = utc_now()
        self.session.flush()

    def revoke(self, runner: LocalPublishRunner) -> None:
        runner.status = "revoked"
        runner.revoked_at = utc_now()
        self.session.flush()

    # --- local asset tokens ------------------------------------------------
    @staticmethod
    def issue_asset_token(runner: LocalPublishRunner, job: PublishJob, asset_id: str) -> str:
        payload = {
            "r": runner.id,
            "j": job.id,
            "a": asset_id,
            "exp": int(time.time()) + ASSET_TOKEN_SECONDS,
        }
        body = urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
        signature = hmac.new(
            runner.token_hash.encode(), body.encode(), hashlib.sha256
        ).hexdigest()
        return f"{body}.{signature}"

    def verify_asset_token(
        self, *, token: str, job_id: str, asset_id: str
    ) -> tuple[ContentAsset, LocalPublishRunner]:
        try:
            body, signature = token.split(".")
            payload = json.loads(urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        except (ValueError, TypeError, KeyError) as exc:
            raise LocalRunnerError("invalid_token", "素材令牌无效") from exc
        runner = self.session.get(LocalPublishRunner, payload.get("r"))
        if runner is None or runner.status != "active":
            raise LocalRunnerError("invalid_token", "发布器已撤销或不存在")
        expected = hmac.new(
            runner.token_hash.encode(), body.encode(), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise LocalRunnerError("invalid_token", "素材令牌签名无效")
        if int(payload.get("exp", 0)) <= time.time():
            raise LocalRunnerError("expired_token", "素材令牌已过期")
        if payload.get("j") != job_id or payload.get("a") != asset_id:
            raise LocalRunnerError("invalid_token", "素材令牌与任务或素材不匹配")
        job = self.session.get(PublishJob, job_id)
        if (
            job is None
            or job.workspace_id != runner.workspace_id
            or job.mode != LOCAL_BROWSER_MODE
        ):
            raise LocalRunnerError("invalid_token", "素材令牌与任务不匹配")
        asset, _path = verified_asset_path(self.session, runner.workspace_id, asset_id)
        return asset, runner

    # --- claim / report ----------------------------------------------------
    def claim(self, runner: LocalPublishRunner) -> dict | None:
        if runner.status != "active":
            raise LocalRunnerError("runner_revoked", "本机发布器已撤销")
        self.heartbeat(runner)
        jobs = list(
            self.session.scalars(
                select(PublishJob)
                .where(
                    PublishJob.workspace_id == runner.workspace_id,
                    PublishJob.mode == LOCAL_BROWSER_MODE,
                    PublishJob.status == "QUEUED",
                )
                .order_by(PublishJob.created_at)
                .limit(20)
            )
        )
        for job in jobs:
            account = self.session.get(PlatformAccount, job.account_id)
            variant = self.session.get(ContentVariant, job.variant_id)
            if account is None or variant is None:
                continue
            from app.models.publishing import PublishApproval

            approval = self.session.get(PublishApproval, job.approval_id)
            block_reason = (
                "审批不存在"
                if approval is None
                else local_route_block_reason(
                    account.platform,
                    variant.content_kind,
                    visibility=approval.visibility,
                    ai_disclosure=bool(approval.ai_disclosure),
                )
            )
            if block_reason:
                try:
                    JobService(self.session).transition(
                        job,
                        "BLOCKED",
                        error=block_reason,
                        clear_lease=True,
                    )
                except JobError:
                    self.session.rollback()
                continue
            if not runner_supports(
                runner,
                platform=account.platform,
                content_kind=variant.content_kind,
                external_account_id=account.external_account_id,
            ):
                continue
            blockers = list(
                self.session.scalars(
                    select(PublishJob)
                    .where(
                        PublishJob.account_id == job.account_id,
                        PublishJob.id != job.id,
                        PublishJob.status.in_(IN_FLIGHT_STATUSES),
                    )
                    .order_by(PublishJob.created_at)
                )
            )
            active_blockers = [
                blocker for blocker in blockers if blocker.status != "RECONCILING"
            ]
            if active_blockers:
                # Same-account serialization: a live submission is still in
                # flight. It will clear its lease/status when it finishes.
                continue
            reconciling = next(
                (blocker for blocker in blockers if blocker.status == "RECONCILING"),
                None,
            )
            if reconciling is not None:
                # Never leave a new job looking queued forever because an
                # older result is unknown. Make the blocker explicit so the
                # operator can verify the original post and resolve it first.
                try:
                    JobService(self.session).transition(
                        job,
                        "BLOCKED",
                        error=(
                            f"同账号存在结果未知的发布 Job {reconciling.id}；"
                            "请先在官方创作中心核对原作品，确认没有作品后取消该 Job，"
                            "再重试本任务"
                        ),
                        clear_lease=True,
                    )
                except JobError:
                    self.session.rollback()
                continue
            result = preflight_target(
                self.session,
                workspace_id=runner.workspace_id,
                task_id=variant.task_id,
                target={
                    "variant_id": job.variant_id,
                    "account_id": job.account_id,
                    "approval_id": job.approval_id,
                    "mode": LOCAL_BROWSER_MODE,
                    "scheduled_at": job.scheduled_at,
                },
                job=job,
            )
            if not result.executable:
                try:
                    JobService(self.session).transition(
                        job,
                        "BLOCKED",
                        error=f"{result.reason_code}: {result.reason}",
                        clear_lease=True,
                    )
                except JobError:
                    self.session.rollback()
                continue

            ledger = JobService(self.session)
            claimed = ledger.claim(job.id, worker_id=runner.id)
            if claimed is None:
                continue
            claimed.lease_expires_at = utc_now() + timedelta(
                seconds=LOCAL_LEASE_SECONDS
            )
            attempt_no = claimed.attempt_count + 1
            claimed.attempt_count = attempt_no
            claimed.last_error = None
            claimed.blocked_reason = None
            self.session.add(claimed)
            self.session.flush()
            attempt = PublishAttempt(
                id=str(uuid4()),
                job_id=claimed.id,
                attempt_no=attempt_no,
                request_digest=request_digest(
                    {"variant_id": variant.id, "payload_hash": variant.payload_hash}
                ),
                receipt={"runner_id": runner.id},
            )
            self.session.add(attempt)
            assets = []
            try:
                verified_assets = [
                    (asset_id, *verified_asset_path(
                        self.session, runner.workspace_id, asset_id
                    ))
                    for asset_id in (variant.asset_ids or [])
                ]
            except PublishingError as exc:
                ledger.transition(
                    claimed, "BLOCKED", error=str(exc), clear_lease=True
                )
                self.session.flush()
                return None
            for asset_id, asset, path in verified_assets:
                token = self.issue_asset_token(runner, claimed, asset.id)
                prefix = get_settings().app_api_prefix.rstrip("/")
                assets.append(
                    {
                        "asset_id": asset.id,
                        "kind": asset.kind,
                        "filename": path.name,
                        "sha256": asset.sha256,
                        "size_bytes": asset.size_bytes,
                        "download_url": (
                            f"{prefix}/publishing/local-runners/assets/{asset.id}"
                            f"?job_id={claimed.id}&token={token}"
                        ),
                    }
                )
            self.session.flush()
            return {
                "job_id": claimed.id,
                "plan_id": claimed.plan_id,
                "attempt_id": attempt.id,
                "lease_token": claimed.lease_token,
                "platform": account.platform,
                "content_kind": variant.content_kind,
                "account": {
                    "external_account_id": account.external_account_id,
                    "nickname": account.nickname,
                },
                "payload": variant.payload,
                "assets": assets,
                "visibility": self._visibility(job),
                "ai_disclosure": self._ai_disclosure(job),
                "scheduled_at": job.scheduled_at,
                "publish_url": PLATFORM_PUBLISH_URLS.get(account.platform),
                "instructions": (
                    "在已登录的可见官方创作页面完成上传和提交；遇到扫码/验证码/"
                    "二次确认时请暂停并在官方页面处理。不要上传 Cookie 或密码。"
                ),
            }
        return None

    def _visibility(self, job: PublishJob) -> str:
        from app.models.publishing import PublishApproval

        approval = self.session.get(PublishApproval, job.approval_id)
        return approval.visibility if approval else "public"

    def _ai_disclosure(self, job: PublishJob) -> bool:
        from app.models.publishing import PublishApproval

        approval = self.session.get(PublishApproval, job.approval_id)
        return bool(approval.ai_disclosure) if approval else False

    def report(
        self,
        runner: LocalPublishRunner,
        job: PublishJob,
        *,
        lease_token: str,
        status: str,
        external_post_id: str | None,
        external_url: str | None,
        evidence: dict,
        error: str | None,
        report_id: str | None,
    ) -> PublishJob:
        if job.workspace_id != runner.workspace_id or job.mode != LOCAL_BROWSER_MODE:
            raise LocalRunnerError("not_found", "任务不属于此发布器")
        if job.status == status:
            # Repeated terminal/phase reports are idempotent; the lease may
            # already be cleared after PUBLISHED.
            return job
        if job.lease_owner != runner.id or job.lease_token != lease_token:
            raise LocalRunnerError("lease_mismatch", "任务租约已失效，请重新领取")
        if status in {"SUBMITTED", "PROCESSING", "PUBLISHED"} and not external_post_id:
            raise LocalRunnerError(
                "evidence_required", "提交/处理/公开状态必须提供平台作品 ID"
            )
        if status == "PUBLISHED" and not sanitize_evidence(evidence):
            raise LocalRunnerError("evidence_required", "公开状态必须提供核验证据")
        if status == "FAILED" and external_post_id:
            raise LocalRunnerError(
                "ambiguous_result", "存在外部作品 ID 时不得标记失败，请报告 RECONCILING"
            )
        attempt = self.session.scalar(
            select(PublishAttempt)
            .where(PublishAttempt.job_id == job.id)
            .order_by(PublishAttempt.attempt_no.desc())
        )
        ledger = JobService(self.session)
        terminal = status in {
            "PUBLISHED",
            "RECONCILING",
            "AUTH_REQUIRED",
            "NEEDS_MANUAL_ACTION",
            "FAILED",
        }
        ledger.transition(
            job,
            status,
            error=error,
            external_post_id=external_post_id,
            clear_lease=terminal,
        )
        if not terminal:
            self.session.execute(
                update(PublishJob)
                .where(PublishJob.id == job.id)
                .values(
                    lease_expires_at=utc_now()
                    + timedelta(seconds=LOCAL_LEASE_SECONDS)
                )
                .execution_options(synchronize_session=False)
            )
            self.session.refresh(job)
        if attempt is not None:
            receipt = dict(attempt.receipt or {})
            receipt.update(
                {
                    "runner_id": runner.id,
                    "report_id": report_id,
                    "reported_status": status,
                    "evidence": sanitize_evidence(evidence),
                }
            )
            attempt.receipt = receipt
            attempt.error = error
            if terminal:
                attempt.finished_at = utc_now()
            self.session.flush()
        if status == "PUBLISHED" and external_post_id:
            account = self.session.get(PlatformAccount, job.account_id)
            if account is not None:
                PublishedPostService(self.session).upsert(
                    workspace_id=job.workspace_id,
                    account_id=account.id,
                    platform=account.platform,
                    external_post_id=external_post_id,
                    external_url=external_url,
                    source="local_runner",
                    job_id=job.id,
                    variant_id=job.variant_id,
                )
        return job

    def fallback_to_assisted(self, job: PublishJob) -> PublishJob:
        if job.mode != LOCAL_BROWSER_MODE:
            raise LocalRunnerError("not_local", "只有本机发布任务可以回退")
        if job.external_post_id:
            raise LocalRunnerError(
                "already_submitted", "已有外部作品 ID，不能回退为辅助发布"
            )
        if job.status not in FALLBACK_ALLOWED:
            raise LocalRunnerError(
                "ambiguous_result",
                f"状态 {job.status} 不能确认未提交；先核查原作品",
            )
        self.session.execute(
            update(PublishJob)
            .where(PublishJob.id == job.id, PublishJob.status == job.status)
            .values(
                mode="assisted",
                status="QUEUED",
                last_error=None,
                blocked_reason=None,
                lease_owner=None,
                lease_token=None,
                lease_expires_at=None,
                updated_at=utc_now(),
            )
            .execution_options(synchronize_session=False)
        )
        self.session.refresh(job)
        JobService(self.session).emit(
            job, "job.fallback_assisted", {"actor": "operator"}
        )
        return job
