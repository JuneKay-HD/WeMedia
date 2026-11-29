"""One-click multi-platform publish bundle.

Creates the condensed variant + approval for every selected account and one
publish plan containing all targets. The whole bundle is one DB transaction;
a failure in any target creates nothing. Assisted mode produces hand-off jobs
only — it never claims a platform publication.
"""

import hashlib
import json
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.asset import ContentAsset
from app.models.publish_hub import PublishJob, PublishPlan
from app.models.publishing import PlatformAccount
from app.models.task import ContentTask
from app.services.publishing.capabilities import (
    ASSISTED_MODE,
    SERVER_MODE,
    capability_for,
)
from app.services.publishing.content import condensed_payload
from app.services.publishing.plans import PlanService, tombstone_idempotency_key
from app.services.publishing.routing import (
    LOCAL_BROWSER_MODE,
    resolve_publish_route,
)
from app.services.publishing.variants import PublishingError, PublishingService

_ASSET_KIND = {"short_video": "video", "image_post": "image"}

# Doc 07 scope: Douyin short_video is the only one-click target; it must not
# silently fall back to an assisted hand-off.
_ONE_CLICK_ONLY = {("douyin", "short_video")}


def approved_publish_assets(session: Session, task: ContentTask) -> list[ContentAsset]:
    kind = _ASSET_KIND.get(task.content_kind)
    if kind is None:
        return []
    return list(
        session.scalars(
            select(ContentAsset).where(
                ContentAsset.workspace_id == task.workspace_id,
                ContentAsset.task_id == task.id,
                ContentAsset.kind == kind,
                ContentAsset.review_status == "approved",
                ContentAsset.lifecycle == "active",
                ContentAsset.is_mock.is_(False),
            )
        )
    )


def _scheduled(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")
    return str(value)


def request_fingerprint(
    task: ContentTask, targets: list[dict], asset_ids: list[str]
) -> str:
    payload = {
        "task_id": task.id,
        "content_revision_id": task.content_revision_id,
        "assets": sorted(asset_ids),
        "targets": sorted(
            
                json.dumps(
                    {
                        "platform": target["platform"],
                        "account_id": target["account_id"],
                        "mode": target.get("mode", ASSISTED_MODE),
                        "visibility": target.get("visibility", "public"),
                        "ai_disclosure": bool(target.get("ai_disclosure")),
                        "scheduled_at": _scheduled(target.get("scheduled_at")),
                    },
                    sort_keys=True,
                )
                for target in targets
            
        ),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


class PublishBundleService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.publishing = PublishingService(session)
        self.plans = PlanService(session)

    def create(
        self,
        *,
        workspace_id: str,
        task: ContentTask,
        targets: list[dict],
        idempotency_key: str,
        approved_by: str,
    ) -> tuple[PublishPlan, list[PublishJob], bool]:
        if not targets:
            raise PublishingError("empty_plan", "至少选择一个发布账号")
        if len({target["platform"] for target in targets}) != len(targets):
            raise PublishingError(
                "duplicate_platform", "每个平台只能选择一个账号"
            )

        assets = approved_publish_assets(self.session, task)
        asset_ids = [asset.id for asset in assets]
        if task.content_kind in _ASSET_KIND and not asset_ids:
            label = "成片" if task.content_kind == "short_video" else "图片"
            raise PublishingError(
                "missing_media",
                f"缺少已审核的真实{label}素材，无法创建发布任务",
            )

        fingerprint = request_fingerprint(task, targets, asset_ids)
        existing = self.session.scalar(
            select(PublishPlan).where(
                PublishPlan.workspace_id == workspace_id,
                PublishPlan.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            if existing.deleted_at is not None:
                # Release the deterministic UI key so this confirmation can
                # create a fresh plan while the old audit row stays hidden.
                existing.idempotency_key = tombstone_idempotency_key(existing)
                self.session.flush()
            else:
                stored = (existing.summary or {}).get("request_fingerprint")
                if stored and stored != fingerprint:
                    raise PublishingError(
                        "idempotency_conflict",
                        "幂等键已用于不同的多平台发布意图",
                    )
                jobs = list(
                    self.session.scalars(
                        select(PublishJob).where(PublishJob.plan_id == existing.id)
                    )
                )
                return existing, jobs, False

        built_targets: list[dict] = []
        route_decisions: dict[str, dict] = {}
        for target in targets:
            platform = target["platform"]
            requested_mode = target.get("mode", "auto")
            account = self.session.get(PlatformAccount, target["account_id"])
            if account is None or account.workspace_id != workspace_id:
                raise PublishingError("account_not_found", "账号不存在")
            if account.platform != platform:
                raise PublishingError("platform_mismatch", "账号与平台不匹配")
            if account.status != "active":
                raise PublishingError("account_inactive", "账号未激活")

            visibility = target.get("visibility", "public")
            ai_disclosure = bool(target.get("ai_disclosure"))
            if (
                (platform, task.content_kind) in _ONE_CLICK_ONLY
                and requested_mode in ("auto", LOCAL_BROWSER_MODE)
                and target.get("scheduled_at") is not None
            ):
                raise PublishingError(
                    "schedule_not_supported",
                    "抖音一键发布只支持立即发布；请清空发布时间后重新确认",
                )
            route_reason = ""
            runner_online = False
            fallback_reason = ""

            if requested_mode == "auto":
                decision = resolve_publish_route(
                    self.session,
                    workspace_id=workspace_id,
                    account=account,
                    content_kind=task.content_kind,
                    visibility=visibility,
                    ai_disclosure=ai_disclosure,
                    allow_assisted=(platform, task.content_kind) not in _ONE_CLICK_ONLY,
                )
                if not decision.executable:
                    raise PublishingError("capability_blocked", decision.reason)
                mode = decision.mode
                route_reason = decision.reason
                runner_online = decision.runner_online
                fallback_reason = decision.fallback_reason
            elif requested_mode == SERVER_MODE:
                raise PublishingError(
                    "server_not_activated",
                    "服务端发布适配器尚未激活，请使用本机发布器或辅助发布",
                )
            elif requested_mode == LOCAL_BROWSER_MODE:
                decision = resolve_publish_route(
                    self.session,
                    workspace_id=workspace_id,
                    account=account,
                    content_kind=task.content_kind,
                    visibility=visibility,
                    ai_disclosure=ai_disclosure,
                    # An explicit local request must never be satisfied by
                    # silently creating an assisted target.
                    allow_assisted=False,
                )
                if not decision.executable or decision.mode != LOCAL_BROWSER_MODE:
                    raise PublishingError(
                        "capability_blocked",
                        decision.fallback_reason or decision.reason,
                    )
                mode = LOCAL_BROWSER_MODE
                route_reason = decision.reason
                runner_online = decision.runner_online
            elif requested_mode == ASSISTED_MODE:
                capability = capability_for(
                    platform, task.content_kind, ASSISTED_MODE
                )
                if capability is None or capability.status != "SUPPORTED":
                    reason = capability.limitations if capability else "未核实该平台能力"
                    raise PublishingError(
                        "capability_blocked",
                        f"{platform} 当前不可辅助发布：{reason}",
                    )
                mode = ASSISTED_MODE
            else:
                raise PublishingError("bad_mode", f"不支持的发布方式 {requested_mode}")

            route_decisions[account.id] = {
                "requested_mode": requested_mode,
                "mode": mode,
                "runner_online": runner_online,
                "reason": route_reason,
                "fallback_reason": fallback_reason,
            }
            payload = condensed_payload(task, platform)
            variant = self.publishing.create_variant(
                workspace_id,
                task.id,
                platform=platform,
                content_kind=task.content_kind,
                payload=payload,
                asset_ids=asset_ids,
            )
            approval = self.publishing.approve_variant(
                workspace_id,
                variant.id,
                account_id=account.id,
                approved_by=approved_by,
                visibility=target.get("visibility", "public"),
                ai_disclosure=bool(target.get("ai_disclosure")),
                scheduled_at=target.get("scheduled_at"),
                schedule_timezone="Asia/Shanghai",
            )
            built_targets.append(
                {
                    "variant_id": variant.id,
                    "account_id": account.id,
                    "approval_id": approval.id,
                    "mode": mode,
                    "scheduled_at": target.get("scheduled_at"),
                }
            )

        plan, jobs, created = self.plans.create_plan(
            workspace_id,
            task.id,
            idempotency_key=idempotency_key,
            targets=built_targets,
        )
        if created:
            plan.summary = {
                **(plan.summary or {}),
                "request_fingerprint": fingerprint,
                "condensed_summary": True,
                # Persist the resolved mode and fallback reason per account so
                # the confirmation and plan pages can explain why a target is
                # assisted instead of claiming it is queued for a local runner.
                "route_decisions": route_decisions,
            }
        self.session.flush()
        return plan, jobs, created
