"""Publish target preflight.

Verifies that a plan target can actually execute before any job is created or
run. ``SUPPORTED`` in the capability registry is documentation evidence only;
a target is executable only when every check below passes — including an
active, unexpired approval whose hash still matches the frozen variant, assets
and account, and a server adapter that is actually activated.

The same checks run at plan-creation time and again at execution time.
"""

from datetime import UTC, datetime

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.models.publish_hub import PublishJob
from app.models.publishing import ContentVariant, PlatformAccount, PublishApproval
from app.services.publishing.capabilities import (
    ASSISTED_MODE,
    SERVER_MODE,
    capability_for,
)
from app.services.publishing.routing import (
    LOCAL_BROWSER_MODE,
    local_runner_for_account,
)
from app.services.publishing.variants import PublishingService


def utc_now() -> datetime:
    return datetime.now(UTC)


class PreflightResult(BaseModel):
    executable: bool
    reason_code: str
    reason: str
    checks: list[dict]


def _fail(reason_code: str, reason: str) -> PreflightResult:
    return PreflightResult(
        executable=False, reason_code=reason_code, reason=reason, checks=[]
    )


def _ok() -> PreflightResult:
    return PreflightResult(executable=True, reason_code="", reason="", checks=[])


def _check(name: str, passed: bool, detail: str) -> dict:
    return {"name": name, "passed": passed, "detail": detail}


def preflight_target(
    session: Session,
    *,
    workspace_id: str,
    task_id: str,
    target: dict,
    job: PublishJob | None = None,
) -> PreflightResult:
    """Validate one plan target against its bound task/variant/account/approval.

    ``job`` is passed when re-checking an existing job at execution time; at
    plan creation it is None.
    """
    checks: list[dict] = []
    variant_id = target["variant_id"]
    account_id = target["account_id"]
    approval_id = target.get("approval_id")
    mode = target.get("mode", SERVER_MODE)
    scheduled_at = target.get("scheduled_at")

    if mode == "mock":
        checks.append(_check("mode", False, "mock is historical only"))
        result = _fail("mock_forbidden", "Historical mock mode cannot be executed")
        result.checks = checks
        return result
    if mode not in (SERVER_MODE, ASSISTED_MODE, LOCAL_BROWSER_MODE):
        checks.append(_check("mode", False, f"Unknown mode {mode}"))
        result = _fail("bad_mode", f"Unknown mode {mode}")
        result.checks = checks
        return result

    variant = session.get(ContentVariant, variant_id)
    checks.append(
        _check(
            "variant_exists",
            variant is not None and variant.workspace_id == workspace_id,
            "Variant must exist in this workspace",
        )
    )
    if variant is None or variant.workspace_id != workspace_id:
        result = _fail("variant_not_found", "Variant not found in this workspace")
        result.checks = checks
        return result

    checks.append(
        _check(
            "variant_task",
            variant.task_id == task_id,
            "Variant must belong to the plan's task",
        )
    )
    if variant.task_id != task_id:
        result = _fail("task_mismatch", "Variant belongs to a different task")
        result.checks = checks
        return result

    account = session.get(PlatformAccount, account_id)
    checks.append(
        _check(
            "account_exists",
            account is not None and account.workspace_id == workspace_id,
            "Account must exist in this workspace",
        )
    )
    if account is None or account.workspace_id != workspace_id:
        result = _fail("account_not_found", "Account not found in this workspace")
        result.checks = checks
        return result

    checks.append(
        _check(
            "platform_match",
            account.platform == variant.platform,
            "Account platform must match variant platform",
        )
    )
    if account.platform != variant.platform:
        result = _fail("platform_mismatch", "Account platform does not match variant platform")
        result.checks = checks
        return result

    checks.append(
        _check(
            "variant_frozen",
            variant.status == "frozen",
            "Variant revision must be approved/frozen",
        )
    )
    if variant.status != "frozen":
        result = _fail("variant_not_frozen", "Variant revision is not approved/frozen")
        result.checks = checks
        return result

    checks.append(
        _check(
            "account_active",
            account.status == "active",
            "Account must be active",
        )
    )
    if account.status != "active":
        result = _fail("account_inactive", f"Account status is {account.status}")
        result.checks = checks
        return result

    if not approval_id:
        checks.append(_check("approval_bound", False, "approval_id is required"))
        result = _fail("approval_required", "Publish targets require an active approval")
        result.checks = checks
        return result

    approval = session.get(PublishApproval, approval_id)
    checks.append(
        _check(
            "approval_exists",
            approval is not None and approval.workspace_id == workspace_id,
            "Approval must exist in this workspace",
        )
    )
    if approval is None or approval.workspace_id != workspace_id:
        result = _fail("approval_not_found", "Approval not found in this workspace")
        result.checks = checks
        return result

    checks.append(
        _check(
            "approval_variant",
            approval.variant_id == variant_id,
            "Approval must bind the target variant",
        )
    )
    if approval.variant_id != variant_id:
        result = _fail("approval_variant_mismatch", "Approval does not bind the target variant")
        result.checks = checks
        return result

    checks.append(
        _check(
            "approval_account",
            approval.account_id == account_id,
            "Approval must bind the target account",
        )
    )
    if approval.account_id != account_id:
        result = _fail("approval_account_mismatch", "Approval does not bind the target account")
        result.checks = checks
        return result

    checks.append(
        _check(
            "approval_active",
            approval.status == "active",
            "Approval must be active (not superseded/revoked)",
        )
    )
    if approval.status != "active":
        result = _fail(
            "approval_inactive", f"Approval is {approval.status}; re-approve to publish"
        )
        result.checks = checks
        return result

    expires_at = approval.expires_at
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    checks.append(
        _check(
            "approval_not_expired",
            expires_at is None or expires_at > utc_now(),
            "Approval must not be expired",
        )
    )
    if expires_at is not None and expires_at <= utc_now():
        result = _fail("approval_expired", "Approval has expired; re-approve to publish")
        result.checks = checks
        return result

    integrity = PublishingService(session).verify_approval_integrity(approval)
    checks.append(
        _check(
            "approval_integrity",
            integrity,
            "Approval hash must match the frozen variant, assets, account and schedule",
        )
    )
    if not integrity:
        result = _fail(
            "approval_stale",
            "Content, assets, account or schedule changed since approval; re-approve",
        )
        result.checks = checks
        return result

    from app.models.asset import ContentAsset

    for asset_id in variant.asset_ids or []:
        asset = session.get(ContentAsset, asset_id)
        usable = bool(
            asset is not None
            and asset.workspace_id == workspace_id
            and asset.review_status == "approved"
            and asset.reviewed_hash == asset.sha256
            and asset.lifecycle == "active"
            and not asset.is_mock
        )
        checks.append(
            _check(
                "asset_available",
                usable,
                f"Asset {asset_id} must still be approved and active",
            )
        )
        if not usable:
            result = _fail(
                "asset_unavailable",
                "发布素材已被修改、撤销或失去审核状态；请重新审核并创建发布计划",
            )
            result.checks = checks
            return result

    normalized_requested = scheduled_at
    if normalized_requested is not None and normalized_requested.tzinfo is None:
        normalized_requested = normalized_requested.replace(tzinfo=UTC)
    normalized_approved = approval.scheduled_at
    if normalized_approved is not None and normalized_approved.tzinfo is None:
        normalized_approved = normalized_approved.replace(tzinfo=UTC)
    schedule_matches = normalized_requested == normalized_approved
    checks.append(
        _check(
            "schedule_matches_approval",
            schedule_matches,
            "Scheduled time must match the approved schedule; rescheduling needs re-approval",
        )
    )
    if not schedule_matches:
        result = _fail(
            "schedule_changed",
            "Scheduled time differs from approval; re-approve with the new schedule",
        )
        result.checks = checks
        return result

    if mode == LOCAL_BROWSER_MODE:
        if account.platform == "douyin" and scheduled_at is not None:
            checks.append(
                _check(
                    "schedule_not_supported",
                    False,
                    "Douyin one-click publish is immediate only",
                )
            )
            result = _fail(
                "schedule_not_supported",
                "抖音一键发布只支持立即发布；请核对原作品后重新确认并生成新计划",
            )
            result.checks = checks
            return result
        # A local job is only created/executed when a runner is online. The
        # confirmation route blocks and asks for a precheck retry rather than
        # queueing work that cannot be claimed.
        require_online = True
        runner = local_runner_for_account(
            session,
            workspace_id=workspace_id,
            account=account,
            content_kind=variant.content_kind,
            require_online=require_online,
        )
        checks.append(
            _check(
                "local_runner_registered",
                runner is not None,
                "Execution requires an online runner; plan creation may queue "
                "a verified runner that is temporarily offline",
            )
        )
        if runner is None:
            result = _fail(
                "runner_unavailable",
                "本机发布器离线，或该账号/内容类型尚未完成试点登记",
            )
            result.checks = checks
            return result
    else:
        capability = capability_for(account.platform, variant.content_kind, mode)
        checks.append(
            _check(
                "capability_known",
                capability is not None,
                f"{mode} capability for {account.platform}/{variant.content_kind} must be verified",
            )
        )
        if capability is None:
            result = _fail(
                "capability_unverified",
                f"No {mode} capability for {account.platform}/{variant.content_kind}",
            )
            result.checks = checks
            return result
        checks.append(
            _check(
                "capability_supported",
                capability.status == "SUPPORTED",
                f"Capability status is {capability.status}: {capability.limitations}",
            )
        )
        if capability.status != "SUPPORTED":
            result = _fail(
                "capability_blocked",
                f"{capability.status}: {capability.limitations}",
            )
            result.checks = checks
            return result

        if mode == SERVER_MODE:
            # SUPPORTED in the registry is documentation evidence; a server
            # adapter is executable only once activated with approved credentials.
            checks.append(
                _check(
                    "server_adapter_activated",
                    False,
                    "Server adapter is not activated; provide an approved test account and "
                    "re-verify official docs first",
                )
            )
            result = _fail(
                "server_not_activated",
                "Server adapter for this platform is not activated; no real publish is attempted",
            )
            result.checks = checks
            return result

    if job is not None and job.mode == "mock":
        result = _fail("mock_forbidden", "Historical mock job cannot be executed")
        result.checks = checks
        return result

    return _ok()
