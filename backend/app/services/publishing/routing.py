"""Per-account publish route resolution.

Priority: activated official server adapter → online verified local runner →
assisted hand-off (only where the caller allows it). A static capability entry
alone never enables an automatic path; a local runner must be registered,
online during confirmation and explicitly list the account/content-kind
binding it has verified. Douyin short_video has no assisted fallback: when the
runner is offline or the intent cannot be automated, the route is blocked with
an explicit reason and the UI offers a precheck retry. Non-public targets and
AI declarations the pinned upstream cannot set are never silently changed.
"""

from datetime import UTC, datetime, timedelta

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.local_publish import LocalPublishRunner
from app.models.publishing import PlatformAccount
from app.services.publishing.capabilities import (
    ASSISTED_MODE,
    SERVER_MODE,
    capability_for,
)

LOCAL_BROWSER_MODE = "local_browser"
ONLINE_WINDOW_SECONDS = 90

# Forms covered by the fixed upstream CLI (social-auto-upload
# v1.0.0-skills.2 / commit 3847fff): bilibili video; douyin video/note;
# xiaohongshu video/note. Any other form stays assisted until a fixed-version
# adapter is checked in and piloted.
LOCAL_SUPPORTED_FORMS: set[tuple[str, str]] = {
    ("bilibili", "short_video"),
    ("douyin", "short_video"),
    ("douyin", "image_post"),
    ("xiaohongshu", "short_video"),
    ("xiaohongshu", "image_post"),
}

# The pinned upstream only exposes a real AI declaration control on Douyin
# video (`sau douyin upload-video --declaration ...`; the uploader refuses to
# publish when the declaration cannot be applied). Douyin notes, Xiaohongshu
# and Bilibili have no equivalent switch at the pinned commit, so a true AI
# declaration keeps those targets on the assisted path.
LOCAL_AI_DECLARATION_FORMS: set[tuple[str, str]] = {("douyin", "short_video")}
DEFAULT_AI_DECLARATION = "内容由AI生成"


def utc_now() -> datetime:
    return datetime.now(UTC)


class RouteDecision(BaseModel):
    mode: str
    executable: bool
    reason: str = ""
    runner_id: str | None = None
    runner_name: str | None = None
    # A registered runner may be temporarily offline. The target is still
    # queued for local_browser so a 90-second heartbeat gap cannot silently
    # downgrade it to assisted; the UI shows "waiting for runner".
    runner_online: bool = False
    # Why an otherwise-local target was resolved to assisted. Empty when the
    # effective mode is the first executable route (no fallback occurred).
    fallback_reason: str = ""


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def online_runners(
    session: Session, workspace_id: str, *, now: datetime | None = None
) -> list[LocalPublishRunner]:
    moment = now or utc_now()
    cutoff = moment - timedelta(seconds=ONLINE_WINDOW_SECONDS)
    return list(
        session.scalars(
            select(LocalPublishRunner).where(
                LocalPublishRunner.workspace_id == workspace_id,
                LocalPublishRunner.status == "active",
                LocalPublishRunner.last_heartbeat_at.is_not(None),
                LocalPublishRunner.last_heartbeat_at >= cutoff,
            )
        )
    )


def runner_supports(
    runner: LocalPublishRunner,
    *,
    platform: str,
    content_kind: str,
    external_account_id: str,
) -> bool:
    if (platform, content_kind) not in LOCAL_SUPPORTED_FORMS:
        return False
    for capability in runner.capabilities or []:
        if (
            capability.get("platform") == platform
            and capability.get("content_kind") == content_kind
            and capability.get("external_account_id") == external_account_id
            # A registered binding without an explicit pilot record never
            # unlocks an automatic route.
            and capability.get("verified_at")
        ):
            return True
    return False


def local_runner_for_account(
    session: Session,
    *,
    workspace_id: str,
    account: PlatformAccount,
    content_kind: str,
    now: datetime | None = None,
    require_online: bool = True,
) -> LocalPublishRunner | None:
    if require_online:
        candidates = online_runners(session, workspace_id, now=now)
    else:
        candidates = list(
            session.scalars(
                select(LocalPublishRunner)
                .where(
                    LocalPublishRunner.workspace_id == workspace_id,
                    LocalPublishRunner.status == "active",
                )
                .order_by(LocalPublishRunner.created_at)
            )
        )
    for runner in candidates:
        if runner_supports(
            runner,
            platform=account.platform,
            content_kind=content_kind,
            external_account_id=account.external_account_id,
        ):
            return runner
    return None


def local_route_block_reason(
    platform: str,
    content_kind: str,
    *,
    visibility: str,
    ai_disclosure: bool,
) -> str:
    """Why a local_browser target must not run for this approval intent.

    Visibility is not exposed by the fixed upstream CLIs, so non-public
    targets stay assisted. AI declarations are only wired where the pinned
    upstream exposes a real declaration control; we never drop a true AI
    declaration just to make the automatic path executable.
    """
    if visibility != "public":
        return "本机一键仅支持 public 可见；当前设置无法自动发布"
    if ai_disclosure and (platform, content_kind) not in LOCAL_AI_DECLARATION_FORMS:
        return (
            f"固定版本上游不支持 {platform}/{content_kind} 的 AI 声明操作；"
            "为保留真实 AI 声明，无法自动发布"
        )
    return ""


def resolve_publish_route(
    session: Session,
    *,
    workspace_id: str,
    account: PlatformAccount,
    content_kind: str,
    visibility: str = "public",
    ai_disclosure: bool = False,
    allow_assisted: bool = True,
    now: datetime | None = None,
) -> RouteDecision:
    server = capability_for(account.platform, content_kind, SERVER_MODE)
    server_reason = "服务端适配器尚未激活"
    if server is None:
        server_reason = "未核实该平台的服务端发布能力"
    elif server.status != "SUPPORTED":
        server_reason = server.limitations or f"服务端能力状态 {server.status}"
    # No server adapter is activated; keep this fail-closed even when the
    # static capability matrix says SUPPORTED.
    server_decision = RouteDecision(
        mode=SERVER_MODE, executable=False, reason=server_reason
    )

    # A local job is only created when a runner is actually online. A stale
    # heartbeat must not silently downgrade to assisted, and it must not queue
    # a job the user believes is already running: the UI blocks and offers a
    # precheck retry instead.
    runner = local_runner_for_account(
        session,
        workspace_id=workspace_id,
        account=account,
        content_kind=content_kind,
        now=now,
        require_online=True,
    )
    runner_online = runner is not None
    block_reason = (
        local_route_block_reason(
            account.platform,
            content_kind,
            visibility=visibility,
            ai_disclosure=ai_disclosure,
        )
        if runner is not None
        else ""
    )
    if runner is not None and not block_reason:
        local_decision = RouteDecision(
            mode=LOCAL_BROWSER_MODE,
            executable=True,
            reason=(
                "本机发布器在线，且该账号/内容类型已登记"
                if runner_online
                else "本机发布器已登记但当前离线；任务会排队等待发布器上线"
            ),
            runner_id=runner.id,
            runner_name=runner.name,
            runner_online=runner_online,
        )
    else:
        local_decision = RouteDecision(
            mode=LOCAL_BROWSER_MODE,
            executable=False,
            reason=(
                block_reason
                if runner is not None
                else "本机发布器未运行/未配对，或该账号/内容类型尚未完成试点登记"
            ),
            runner_id=runner.id if runner else None,
            runner_name=runner.name if runner else None,
            runner_online=runner_online,
            fallback_reason=block_reason,
        )

    if not allow_assisted:
        # Douyin short_video is the one-click scope: no assisted/ZIP fallback.
        # Returning the blocked local decision lets the UI explain why and
        # offer a precheck retry instead of creating a misleading job.
        return local_decision

    assisted = capability_for(account.platform, content_kind, ASSISTED_MODE)
    assisted_supported = assisted is not None and assisted.status == "SUPPORTED"
    assisted_decision = RouteDecision(
        mode=ASSISTED_MODE,
        executable=assisted_supported,
        reason=(
            ""
            if assisted_supported
            else (
                assisted.limitations
                if assisted is not None
                else "未核实该平台的辅助发布路径"
            )
        ),
        # Keep the local rejection reason visible when assisted is chosen as
        # the fallback, so confirmation can explain the mode change.
        fallback_reason=local_decision.fallback_reason,
    )

    for decision in (server_decision, local_decision, assisted_decision):
        if decision.executable:
            return decision
    return RouteDecision(
        mode=ASSISTED_MODE,
        executable=False,
        reason=(
            f"无可执行发布路径：{server_decision.reason}；"
            f"{local_decision.reason}；{assisted_decision.reason}"
        ),
        fallback_reason=local_decision.fallback_reason,
    )
