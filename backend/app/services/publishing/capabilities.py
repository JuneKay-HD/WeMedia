"""Verified platform capability registry.

Every entry cites the official documentation we actually checked (see
docs/platform-capabilities.md). Statuses:
  SUPPORTED   — official docs confirm the capability; still requires the
                workspace to obtain the platform-side approval/scopes.
  BLOCKED     — capability exists but is invite-only / not granted to us.
  UNVERIFIED  — we could not confirm from current official docs.
  UNSUPPORTED — the platform offers no such open capability.

`mode` describes how a publish job can be executed:
  server   — fully server-side API publish
  assisted — hand-off (share SDK / H5 / manual export); no external publish
             fact is created by us
"""

from pydantic import BaseModel


class PlatformCapability(BaseModel):
    platform: str
    content_kind: str  # article|image_post|short_video
    mode: str  # server|assisted
    status: str  # SUPPORTED|BLOCKED|UNVERIFIED|UNSUPPORTED
    evidence_url: str
    checked_at: str  # ISO date of the manual verification
    required_scopes: list[str] = []
    limitations: str = ""


# Snapshot of docs/platform-capabilities.md (checked 2026-10-29). Update the
# doc first, then mirror it here — never the other way around.
CAPABILITIES: list[PlatformCapability] = [
    PlatformCapability(
        platform="xiaohongshu",
        content_kind="image_post",
        mode="assisted",
        status="SUPPORTED",
        evidence_url="https://agora.xiaohongshu.com/doc/ability",
        checked_at="2026-10-29",
        required_scopes=["app_review"],
        limitations="官方分享 SDK 客户端交接；无服务端普通笔记发布 API。",
    ),
    PlatformCapability(
        platform="xiaohongshu",
        content_kind="image_post",
        mode="server",
        status="UNSUPPORTED",
        evidence_url="https://open.xiaohongshu.com/document/developer/file/342",
        checked_at="2026-10-29",
        limitations="电商 OAuth 不是创作者笔记发布授权。",
    ),
    PlatformCapability(
        platform="weibo",
        content_kind="article",
        mode="server",
        status="SUPPORTED",
        evidence_url="https://open.weibo.com/wiki/2/statuses/update",
        checked_at="2026-10-29",
        limitations="文本/长文；头条文章接口已作废，不得使用。",
    ),
    PlatformCapability(
        platform="weibo",
        content_kind="image_post",
        mode="server",
        status="SUPPORTED",
        evidence_url="https://open.weibo.com/wiki/2/statuses/share",
        checked_at="2026-10-29",
        limitations="安全域链接 + 可选单图；多图为高级权限。",
    ),
    PlatformCapability(
        platform="weibo",
        content_kind="short_video",
        mode="server",
        status="BLOCKED",
        evidence_url="https://open.weibo.com/wiki/Video/api",
        checked_at="2026-10-29",
        limitations="视频上传为政务/媒体/机构定向接入，个人不可接入。",
    ),
    PlatformCapability(
        platform="douyin",
        content_kind="short_video",
        mode="server",
        status="BLOCKED",
        evidence_url="https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/video-management/douyin/create-video/upload-video",
        checked_at="2026-10-29",
        required_scopes=["video.create.bind"],
        limitations="video.create.bind 为能力实验室定向权限，本项目未获得。",
    ),
    PlatformCapability(
        platform="douyin",
        content_kind="short_video",
        mode="assisted",
        status="SUPPORTED",
        evidence_url="https://developer.open-douyin.com/docs/resource/zh-CN/dop/ability/opensdk/content-management/share-and-publish-to-douyin",
        checked_at="2026-10-29",
        required_scopes=["aweme.share", "h5.share"],
        limitations="App/H5 投稿交接，需相应 scope。",
    ),
    PlatformCapability(
        platform="douyin",
        content_kind="image_post",
        mode="server",
        status="UNVERIFIED",
        evidence_url="https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/video-management/douyin/create-image-text/image-upload",
        checked_at="2026-10-29",
        limitations="图片上传存在，完整图文发布闭环未核实。",
    ),
    PlatformCapability(
        platform="zhihu",
        content_kind="article",
        mode="server",
        status="UNVERIFIED",
        evidence_url="https://www.zhihu.com/",
        checked_at="2026-10-29",
        limitations="官方开放文档本轮未能核实（页面 422/403）；纯人工回填。",
    ),
    PlatformCapability(
        platform="xiaohongshu",
        content_kind="short_video",
        mode="assisted",
        status="SUPPORTED",
        evidence_url="https://agora.xiaohongshu.com/doc/ability",
        checked_at="2026-10-29",
        required_scopes=["app_review"],
        limitations="官方分享 SDK 支持单视频交接；无服务端发布 API。",
    ),
    PlatformCapability(
        platform="bilibili",
        content_kind="short_video",
        mode="assisted",
        status="SUPPORTED",
        evidence_url="https://member.bilibili.com/platform/upload/video/frame",
        checked_at="2026-10-29",
        limitations="服务端投稿需企业应用；当前仅辅助导出并在创作中心人工上传。",
    ),
    PlatformCapability(
        platform="bilibili",
        content_kind="article",
        mode="assisted",
        status="SUPPORTED",
        evidence_url="https://member.bilibili.com/platform/upload/text/edit",
        checked_at="2026-10-29",
        limitations="服务端专栏需企业应用；当前仅辅助导出并在创作中心人工发布。",
    ),
    PlatformCapability(
        platform="bilibili",
        content_kind="short_video",
        mode="server",
        status="BLOCKED",
        evidence_url="https://open.bilibili.com/",
        checked_at="2026-10-29",
        required_scopes=["ARC_BASE"],
        limitations="视频投稿需企业入驻应用；本项目未获得。",
    ),
    PlatformCapability(
        platform="bilibili",
        content_kind="article",
        mode="server",
        status="BLOCKED",
        evidence_url="https://open.bilibili.com/",
        checked_at="2026-10-29",
        required_scopes=["ATC_BASE"],
        limitations="专栏投稿需企业入驻应用；本项目未获得。",
    ),
    PlatformCapability(
        platform="kuaishou",
        content_kind="short_video",
        mode="server",
        status="SUPPORTED",
        evidence_url="https://open.kuaishou.com/",
        checked_at="2026-10-29",
        required_scopes=["user_video_publish"],
        limitations="需用户 OAuth 且 scope 获批后才可真实发布。",
    ),
]

MOCK_MODE = "mock"  # historical only: readable, never executable
ASSISTED_MODE = "assisted"
SERVER_MODE = "server"


def capability_for(platform: str, content_kind: str, mode: str) -> PlatformCapability | None:
    if mode == MOCK_MODE:
        # The mock shortcut no longer exists. A historical mock capability is
        # never reported as executable.
        return None
    for capability in CAPABILITIES:
        if (
            capability.platform == platform
            and capability.content_kind == content_kind
            and capability.mode == mode
        ):
            return capability
    return None
