"""Read-only precheck for a desktop publish account.

Runs the upstream `check` command in the same environment the runner will use
and returns human-readable diagnostics. It never returns cookies, tokens or
full browser storage. The UI uses this before creating a job; the executor
repeats the check immediately before upload.
"""

import os
from pathlib import Path

from app.services.local_publisher.accounts import (
    AccountMapError,
    binding_for,
    load_account_map,
)
from app.services.local_publisher.commands import (
    CommandBuildError,
    check_command,
)
from app.services.local_publisher.executor import (
    LocalExecutionError,
    default_command_runner,
)
from app.services.local_publisher.outcome import redact_text

CHECK_TIMEOUT_SECONDS = 120.0


def upstream_root() -> Path | None:
    configured = os.environ.get("SAU_CLI", "").strip()
    if not configured:
        return None
    path = Path(configured).expanduser().resolve()
    # The upstream checkout is only discoverable when SAU_CLI points at
    # sau_cli.py; a PATH-installed `sau` has no sibling cookies directory.
    return path.parent if path.suffix.lower() == ".py" else None


def _session_file(platform: str, alias: str, binding: dict) -> Path | None:
    if platform == "bilibili":
        value = binding.get("account_file")
        return Path(str(value)).expanduser() if value else None
    root = upstream_root()
    return root / "cookies" / f"{platform}_{alias}.json" if root else None


def check_local_account(
    platform: str,
    external_account_id: str,
    *,
    account_map: dict | None = None,
    command_runner=default_command_runner,
    timeout: float = CHECK_TIMEOUT_SECONDS,
) -> dict:
    result = {
        "platform": platform,
        "external_account_id": external_account_id,
        "status": "invalid",
        "account_alias": None,
        "session_file": None,
        "session_file_exists": False,
        "cli": os.environ.get("SAU_CLI") or None,
        "python": os.environ.get("SAU_PYTHON") or None,
        "playwright_browsers_path": os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or None,
        "exit_code": None,
        "timed_out": False,
        "diagnostics": [],
        "output_tail": "",
    }
    try:
        mapping = account_map if account_map is not None else load_account_map()
        binding = binding_for(mapping, platform, external_account_id)
    except AccountMapError as exc:
        result.update(
            status="error",
            diagnostics=[str(exc), "检查 APP_LOCAL_RUNNER_ACCOUNTS_FILE 与账号外部 ID 是否匹配"],
        )
        return result

    alias = str(binding["account"])
    result["account_alias"] = alias
    cli = os.environ.get("SAU_CLI", "").strip()
    cli_path = Path(cli).expanduser() if cli else None
    if cli_path and cli_path.suffix.lower() == ".py" and not cli_path.is_file():
        result["diagnostics"].append(f"SAU_CLI 文件不存在：{cli}")
    python = os.environ.get("SAU_PYTHON", "").strip()
    if python and not Path(python).expanduser().is_file():
        result["diagnostics"].append(f"SAU_PYTHON 文件不存在：{python}")

    browsers = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if browsers and not Path(browsers).expanduser().is_dir():
        result["diagnostics"].append(f"PLAYWRIGHT_BROWSERS_PATH 目录不存在：{browsers}")

    session = _session_file(platform, alias, binding)
    result["session_file"] = str(session) if session else None
    exists = bool(session and session.is_file() and session.stat().st_size > 0)
    result["session_file_exists"] = exists
    if session is None:
        result["diagnostics"].append("无法从 SAU_CLI 推导上游目录，未找到会话文件")
        return result
    if not exists:
        result["diagnostics"].append(
            f"会话文件不存在或为空：{session}；请先执行 sau {platform} login --account {alias}"
        )
        return result

    try:
        command = check_command(platform, binding)
    except (CommandBuildError, KeyError) as exc:
        result.update(status="error", diagnostics=[*result["diagnostics"], str(exc)])
        return result

    working_directory = upstream_root() or Path.cwd()
    try:
        checked = command_runner(command, cwd=working_directory, timeout=timeout)
    except LocalExecutionError as exc:
        result.update(
            status="error",
            diagnostics=[*result["diagnostics"], str(exc)],
        )
        return result

    result["exit_code"] = checked.returncode
    result["timed_out"] = checked.timed_out
    output = f"{checked.stdout or ''}\n{checked.stderr or ''}".strip()
    result["output_tail"] = redact_text(output)
    if checked.timed_out:
        result["status"] = "error"
        result["diagnostics"].append("会话检查超时；请确认浏览器环境可用后重试")
    elif checked.returncode == 0 and "valid" in (checked.stdout or "").lower():
        result["status"] = "valid"
        result["diagnostics"].append("会话检查通过，可以使用本机一键发布")
    else:
        result["status"] = "invalid"
        result["diagnostics"].append(
            f"会话检查未通过（退出码 {checked.returncode}）；请重新登录或检查浏览器环境"
        )
        if checked.stderr:
            result["diagnostics"].append("上游错误见 output_tail")
    return result
