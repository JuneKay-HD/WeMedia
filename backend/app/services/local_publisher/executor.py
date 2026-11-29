"""Execute one claimed local_browser job with the desktop adapters."""

import hashlib
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.services.local_publisher.accounts import AccountMapError, binding_for
from app.services.local_publisher.commands import (
    CommandBuildError,
    browser_mode_args,
    check_command,
    upload_command,
)
from app.services.local_publisher.outcome import ExecutionOutcome, parse_outcome
from app.services.local_publisher.video_normalize import (
    NormalizedVideo,
    VideoNormalizationError,
    normalization_enabled,
    normalize_video_for_upload,
)


class LocalExecutionError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class CommandResult:
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool = False


def _timeout() -> float:
    try:
        return max(30.0, float(os.environ.get("SAU_CLI_TIMEOUT_SECONDS", "900")))
    except ValueError:
        return 900.0


def default_command_runner(
    command: list[str], *, cwd: Path, timeout: float | None = None
) -> CommandResult:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=timeout if timeout is not None else _timeout(),
            cwd=cwd,
            env=env,
            check=False,
        )
    except FileNotFoundError as exc:
        raise LocalExecutionError(
            "command_not_found", f"上游 CLI 不存在：{command[0]}"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        return CommandResult(
            returncode=None,
            stdout=exc.stdout or "",
            stderr=exc.stderr or "",
            timed_out=True,
        )
    return CommandResult(
        returncode=completed.returncode,
        stdout=completed.stdout or "",
        stderr=completed.stderr or "",
    )


def default_asset_downloader(url: str) -> bytes:
    base = os.environ.get("APP_API_BASE_URL", "http://localhost:8000/api/v1")
    parsed = urlparse(url)
    if parsed.scheme and parsed.netloc:
        target = url
    else:
        origin = urlparse(base)
        target = f"{origin.scheme}://{origin.netloc}{url}"
    response = httpx.get(target, timeout=120.0, follow_redirects=True)
    response.raise_for_status()
    return response.content


class LocalPublishExecutor:
    def __init__(
        self,
        *,
        claim: dict,
        account_map: dict,
        report,
        command_runner=default_command_runner,
        asset_downloader=default_asset_downloader,
        video_normalizer=normalize_video_for_upload,
        work_root: str | Path | None = None,
    ) -> None:
        self.claim = claim
        self.account_map = account_map
        self.report = report
        self.command_runner = command_runner
        self.asset_downloader = asset_downloader
        self.video_normalizer = video_normalizer
        self.work_root = Path(work_root) if work_root else None

    def _binding(self) -> dict:
        return binding_for(
            self.account_map,
            self.claim["platform"],
            self.claim["account"]["external_account_id"],
        )

    def _download_assets(self, workdir: Path) -> tuple[Path | None, list[Path]]:
        video: Path | None = None
        images: list[Path] = []
        for asset in self.claim.get("assets") or []:
            content = self.asset_downloader(asset["download_url"])
            if len(content) != int(asset.get("size_bytes") or len(content)):
                raise LocalExecutionError("asset_mismatch", f"素材大小不符：{asset['asset_id']}")
            digest = hashlib.sha256(content).hexdigest()
            if digest != asset.get("sha256"):
                raise LocalExecutionError("asset_mismatch", f"素材哈希不符：{asset['asset_id']}")
            suffix = Path(str(asset.get("filename") or "")).suffix or ".bin"
            if asset.get("kind") == "video":
                # Use the same video.mp4 name the operator manually validated.
                # The bytes and SHA-256 are still the approved asset; the name
                # only removes one difference between manual and automated
                # upload while diagnostics compare the two.
                path = workdir / f"video{suffix}"
            else:
                path = workdir / f"{asset['asset_id']}{suffix}"
            path.write_bytes(content)
            if asset.get("kind") == "video":
                video = path
            elif asset.get("kind") == "image":
                images.append(path)
        return video, images

    def run(self) -> ExecutionOutcome:
        try:
            binding = self._binding()
        except AccountMapError as exc:
            outcome = ExecutionOutcome(
                "FAILED", error=str(exc), evidence={"kind": "account_mapping"}
            )
            self.report(outcome)
            return outcome

        with tempfile.TemporaryDirectory(
            prefix="local-publish-",
            dir=str(self.work_root) if self.work_root and self.work_root.is_dir() else None,
        ) as temporary:
            workdir = Path(temporary)
            normalization: NormalizedVideo | None = None
            try:
                video, images = self._download_assets(workdir)
                try:
                    check = self.command_runner(
                        check_command(self.claim["platform"], binding), cwd=workdir
                    )
                except LocalExecutionError as exc:
                    outcome = ExecutionOutcome(
                        "FAILED", error=str(exc), evidence={"kind": "command_not_found"}
                    )
                    self.report(outcome)
                    return outcome
                if check.timed_out or check.returncode != 0:
                    outcome = ExecutionOutcome(
                        "AUTH_REQUIRED",
                        error="本机账号会话检查失败；请先在官方页面完成登录/验证",
                        evidence={
                            "kind": "session_check_failed",
                            "exit_code": check.returncode,
                            "stderr": check.stderr[-500:],
                        },
                    )
                    self.report(outcome)
                    return outcome

                if (
                    video is not None
                    and self.claim["platform"] == "douyin"
                    and normalization_enabled()
                ):
                    # Opt-in experiment only. Douyin's parser accepted the
                    # approved source MP4 in manual testing while the
                    # re-encoded derivative still failed, so the default path
                    # uploads the original asset byte-for-byte. Bilibili's
                    # biliup path preserves the approved soft subtitle track
                    # and is never transcoded.
                    normalization = self.video_normalizer(video, workdir)
                    video = Path(normalization.path)

                command = upload_command(
                    self.claim["platform"],
                    self.claim["content_kind"],
                    binding,
                    self.claim,
                    video_path=video,
                    image_paths=images,
                )
            except Exception as exc:
                # Everything in this block happens before SUBMITTING, so a
                # local setup/asset/network failure is safe to mark FAILED and
                # release the lease instead of leaving the job VALIDATING.
                if isinstance(exc, VideoNormalizationError):
                    kind = "video_normalize"
                elif isinstance(exc, (CommandBuildError, LocalExecutionError)):
                    kind = "preflight"
                else:
                    kind = "preflight_unexpected"
                outcome = ExecutionOutcome(
                    "FAILED",
                    error=str(exc)[:1000],
                    evidence={"kind": kind, "error_type": type(exc).__name__},
                )
                self.report(outcome)
                return outcome

            # The platform may accept the upload from here on. Mark SUBMITTING
            # before invoking the upstream command so a crash is ambiguous and
            # recovered as RECONCILING rather than silently re-submitted.
            self.report(
                ExecutionOutcome(
                    "SUBMITTING",
                    evidence={
                        "kind": "upstream_started",
                        "command_head": [
                            Path(command[0]).name,
                            *command[1:3],
                        ],
                        "upstream_version": os.environ.get("SAU_CLI_VERSION"),
                        "upstream_commit": os.environ.get("SAU_CLI_COMMIT"),
                        "upstream_patch": os.environ.get("SAU_CLI_PATCH"),
                        "browser_mode": browser_mode_args()[0].removeprefix("--"),
                        **(
                            {"video_transcode": normalization.evidence}
                            if normalization is not None
                            else {}
                        ),
                    },
                )
            )
            try:
                result = self.command_runner(command, cwd=workdir)
            except LocalExecutionError as exc:
                outcome = ExecutionOutcome(
                    "FAILED", error=str(exc), evidence={"kind": "command_not_found"}
                )
                self.report(outcome)
                return outcome
            outcome = parse_outcome(
                self.claim["platform"],
                returncode=result.returncode or 0,
                stdout=result.stdout,
                stderr=result.stderr,
                timed_out=result.timed_out,
            )
            outcome = ExecutionOutcome(
                outcome.status,
                external_post_id=outcome.external_post_id,
                external_url=outcome.external_url,
                error=outcome.error,
                evidence={
                    **outcome.evidence,
                    "upstream_version": os.environ.get("SAU_CLI_VERSION"),
                    "upstream_commit": os.environ.get("SAU_CLI_COMMIT"),
                    "upstream_patch": os.environ.get("SAU_CLI_PATCH"),
                    "browser_mode": browser_mode_args()[0].removeprefix("--"),
                    **(
                        {"video_transcode": normalization.evidence}
                        if normalization is not None
                        else {}
                    ),
                },
            )
            self.report(outcome)
            return outcome
