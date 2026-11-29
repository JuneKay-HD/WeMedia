"""Local account mapping for the desktop publisher.

The server knows only the platform's external account id. The desktop runner
maps that id to its own `sau --account` alias and optional platform options.
This file never contains cookies; Bilibili points to an existing biliup
account file that stays on the desktop.
"""

import json
import os
from pathlib import Path


class AccountMapError(ValueError):
    pass


def default_mapping_path() -> Path:
    return Path(
        os.environ.get("APP_LOCAL_RUNNER_ACCOUNTS_FILE", "")
    ).expanduser()


def load_account_map(path: str | Path | None = None) -> dict:
    target = Path(path).expanduser() if path else default_mapping_path()
    if not str(target) or not target.is_file():
        raise AccountMapError(
            "缺少本机账号映射文件；设置 APP_LOCAL_RUNNER_ACCOUNTS_FILE 指向 JSON"
        )
    try:
        # PowerShell's Set-Content/Out-File may prepend a UTF-8 BOM;
        # utf-8-sig accepts both BOM and plain UTF-8.
        data = json.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise AccountMapError("本机账号映射文件不是有效 JSON") from exc
    if not isinstance(data, dict):
        raise AccountMapError("本机账号映射根节点必须是对象")
    return data


def binding_for(account_map: dict, platform: str, external_account_id: str) -> dict:
    platform_map = account_map.get(platform)
    if not isinstance(platform_map, dict):
        raise AccountMapError(f"本机账号映射缺少平台 {platform}")
    binding = platform_map.get(external_account_id)
    if not isinstance(binding, dict):
        raise AccountMapError(
            f"本机账号映射缺少 {platform}/{external_account_id}；"
            "请在该桌面账号完成登录并在映射中登记"
        )
    if not str(binding.get("account") or "").strip():
        raise AccountMapError("账号映射缺少 sau --account 别名")
    if platform == "bilibili":
        if not str(binding.get("account_file") or "").strip():
            raise AccountMapError("Bilibili 映射缺少 account_file（biliup 账号文件）")
        if not str(binding.get("biliup") or "").strip():
            raise AccountMapError("Bilibili 映射缺少固定版本的 biliup 路径")
        if binding.get("tid") is None:
            raise AccountMapError("Bilibili 映射缺少投稿分区 tid")
    return binding
