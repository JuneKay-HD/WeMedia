"""Map an approved publish job to fixed-version upstream CLI commands.

Douyin and Xiaohongshu use the `sau` CLI from social-auto-upload
(v1.0.0-skills.2 / commit 3847fff as recorded in the integration docs).
Bilibili uses a pinned `biliup` executable directly so the upstream wrapper
cannot auto-download or auto-update an unpinned binary at publish time.
"""

import os
import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from app.services.publishing.routing import (
    DEFAULT_AI_DECLARATION,
    LOCAL_AI_DECLARATION_FORMS,
)

SHANGHAI = timezone(timedelta(hours=8))
SAU_PLATFORMS = {"douyin", "xiaohongshu"}


class CommandBuildError(ValueError):
    pass


def browser_mode_args() -> list[str]:
    """Douyin's upload page can reject headless Chromium.

    The upstream maintainers report that headed mode is required for the
    version_2 publisher. Keep headless as the default, but allow the desktop
    runner to opt into a visible browser with ``SAU_HEADED=1`` so an operator
    can also solve a captcha or inspect the page.
    """
    value = os.environ.get("SAU_HEADED", "").strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return ["--headed"]
    return ["--headless"]


def sau_command() -> list[str]:
    configured = os.environ.get("SAU_CLI", "sau").strip() or "sau"
    path = Path(configured).expanduser()
    if path.suffix.lower() == ".py":
        # The upstream CLI has its own venv/dependencies. Use SAU_PYTHON when
        # provided instead of assuming this backend's interpreter.
        return [os.environ.get("SAU_PYTHON", sys.executable), str(path)]
    return [str(path)]


def _schedule_text(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise CommandBuildError("排期时间格式无效") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=SHANGHAI)
    return parsed.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M")


def _schedule_timestamp(value: str | None) -> int | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise CommandBuildError("排期时间格式无效") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=SHANGHAI)
    return int(parsed.timestamp())


def _tags(claim: dict) -> str:
    tags = [
        str(tag).strip().lstrip("#")
        for tag in (claim.get("payload", {}).get("tags") or [])
        if str(tag).strip()
    ]
    return ",".join(tags)


def _title_body(claim: dict) -> tuple[str, str]:
    payload = claim.get("payload", {})
    title = str(payload.get("title") or "").strip()
    body = str(payload.get("body") or payload.get("summary") or "").strip()
    if not title:
        raise CommandBuildError("发布摘要缺少标题")
    return title, body


def check_command(platform: str, binding: dict) -> list[str]:
    account = binding["account"]
    if platform == "bilibili":
        account_file = Path(binding["account_file"]).expanduser()
        if not account_file.is_file():
            raise CommandBuildError(f"Bilibili 账号文件不存在：{account_file}")
        return [str(Path(binding["biliup"]).expanduser()), "-u", str(account_file), "renew"]
    if platform not in SAU_PLATFORMS:
        raise CommandBuildError(f"平台 {platform} 没有固定版本本机适配器")
    return [*sau_command(), platform, "check", "--account", account]


def upload_command(
    platform: str,
    content_kind: str,
    binding: dict,
    claim: dict,
    *,
    video_path: Path | None,
    image_paths: list[Path],
) -> list[str]:
    title, body = _title_body(claim)
    tags = _tags(claim)
    schedule = _schedule_text(claim.get("scheduled_at"))
    if platform == "douyin" and claim.get("scheduled_at"):
        raise CommandBuildError(
            "抖音一键发布只支持立即发布；请核对原作品后重新确认并生成新计划"
        )
    if (
        claim.get("ai_disclosure")
        and (platform, content_kind) not in LOCAL_AI_DECLARATION_FORMS
    ):
        # Never drop a true AI declaration to make the automatic path work.
        raise CommandBuildError(
            f"固定版本上游不支持 {platform}/{content_kind} 的 AI 声明操作"
        )

    if platform == "bilibili":
        if content_kind != "short_video" or video_path is None:
            raise CommandBuildError("Bilibili 本机适配器只支持视频")
        command = [
            str(Path(binding["biliup"]).expanduser()),
            "-u",
            str(Path(binding["account_file"]).expanduser()),
            "upload",
            str(video_path),
            "--title",
            title,
            "--desc",
            body,
            "--tid",
            str(int(binding["tid"])),
        ]
        if tags:
            command.extend(["--tag", tags])
        thumbnail = binding.get("thumbnail")
        if thumbnail:
            cover = Path(str(thumbnail)).expanduser()
            if not cover.is_file():
                raise CommandBuildError(f"Bilibili 封面不存在：{cover}")
            command.extend(["--cover", str(cover)])
        timestamp = _schedule_timestamp(claim.get("scheduled_at"))
        if timestamp:
            command.extend(["--dtime", str(timestamp)])
        return command

    if platform not in SAU_PLATFORMS:
        raise CommandBuildError(f"平台 {platform} 没有固定版本本机适配器")
    account = binding["account"]
    command = sau_command()
    if content_kind == "short_video":
        if video_path is None:
            raise CommandBuildError("视频任务缺少视频素材")
        command.extend(
            [
                platform,
                "upload-video",
                "--account",
                account,
                "--file",
                str(video_path),
                "--title",
                title,
                "--desc",
                body,
                *browser_mode_args(),
            ]
        )
    elif content_kind == "image_post":
        if not image_paths:
            raise CommandBuildError("图文任务缺少图片素材")
        command.extend(
            [
                platform,
                "upload-note",
                "--account",
                account,
                "--images",
                *[str(path) for path in image_paths],
                "--title",
                title,
                "--note",
                body,
                *browser_mode_args(),
            ]
        )
    else:
        raise CommandBuildError(f"{platform}/{content_kind} 无固定版本本机适配器")
    if tags:
        command.extend(["--tags", tags])
    if content_kind == "short_video" and binding.get("thumbnail"):
        thumbnail = Path(str(binding["thumbnail"])).expanduser()
        if not thumbnail.is_file():
            raise CommandBuildError(f"{platform} 封面不存在：{thumbnail}")
        command.extend(["--thumbnail", str(thumbnail)])
    if schedule and platform != "douyin":
        if platform not in SAU_PLATFORMS:
            raise CommandBuildError(f"{platform} 不支持本机排期")
        command.extend(["--schedule", schedule])
    if claim.get("ai_disclosure"):
        # Douyin video is the only pinned-upstream form with a real
        # declaration control. The uploader raises if the option cannot be
        # applied, so this cannot silently publish without the declaration.
        declaration = str(
            binding.get("ai_declaration") or DEFAULT_AI_DECLARATION
        ).strip()
        if not declaration:
            raise CommandBuildError("AI 声明文本为空，拒绝在未声明情况下发布")
        command.extend(["--declaration", declaration])
    return command


def now_utc() -> datetime:
    return datetime.now(UTC)
