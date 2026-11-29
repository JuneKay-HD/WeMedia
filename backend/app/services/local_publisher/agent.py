"""Loopback-only pairing agent for the desktop publisher.

The browser cannot (and must not) modify the server or a remote process
environment. Instead the user starts this agent locally. After the normal
server-side runner registration, the browser hands the one-time runner token
to the agent over 127.0.0.1, together with a short code shown in the agent's
own console. The agent validates the token, starts the existing runner loop as
a child process with the token only in that child's environment, and never
returns or logs the token.

Security boundaries:
- bind to 127.0.0.1 only and reject non-loopback peers;
- CORS allow-list from APP_CORS_ORIGINS plus local dev origins;
- one-time pairing code, user-confirmed in the agent console;
- JSON-only POST, bounded body, no token in URL, response or logs;
- token lives in memory and the child process environment only;
- unpair/revoke terminates the child; a revoked token makes it exit.
"""

import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

from app.services.local_publisher.diagnostics import check_local_account

MAX_BODY_BYTES = 64 * 1024
PAIR_ATTEMPTS = 5
DEFAULT_AGENT_PORT = 8765
DEV_ORIGINS = {
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
}


class AgentError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def allowed_origins() -> set[str]:
    origins = set(DEV_ORIGINS)
    raw = os.environ.get("APP_CORS_ORIGINS", "").strip()
    if not raw:
        return origins
    try:
        parsed = json.loads(raw)
    except ValueError:
        parsed = [item.strip() for item in raw.split(",") if item.strip()]
    if isinstance(parsed, list):
        origins.update(str(item) for item in parsed if item)
    return origins


def _api_base() -> str:
    return os.environ.get(
        "APP_API_BASE_URL", "http://localhost:8000/api/v1"
    ).rstrip("/")


def _validate_token(token: str, api_base: str) -> str:
    with httpx.Client(timeout=10.0, trust_env=False) as client:
        response = client.post(
            f"{api_base}/publishing/local-runners/heartbeat",
            headers={"X-Local-Runner-Token": token},
        )
    if response.status_code != 200:
        raise AgentError(401, "invalid_token", "发布器令牌无效或已撤销")
    return str(response.json().get("name") or "")


def _launch_runner(token: str, api_base: str) -> subprocess.Popen:
    environment = dict(os.environ)
    environment["APP_LOCAL_RUNNER_TOKEN"] = token
    environment["APP_API_BASE_URL"] = api_base
    backend_root = Path(__file__).resolve().parents[3]
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "app.cli.local_publisher",
            "run-loop",
            "--interval",
            "2",
        ],
        cwd=backend_root,
        env=environment,
        stdin=subprocess.DEVNULL,
    )


class AgentState:
    def __init__(
        self,
        *,
        pair_code: str | None = None,
        token_validator=_validate_token,
        launcher=_launch_runner,
        checker=check_local_account,
    ) -> None:
        self.lock = threading.RLock()
        self.pair_code: str | None = pair_code or f"{secrets.randbelow(1_000_000):06d}"
        self.failed_pair_attempts = 0
        self.token: str | None = None
        self.control_token: str | None = None
        self.runner_name: str | None = None
        self.child: subprocess.Popen | None = None
        self.last_exit_code: int | None = None
        self.last_error: str | None = None
        self.token_validator = token_validator
        self.launcher = launcher
        self.checker = checker

    def _print_pair_code(self) -> None:
        if self.pair_code:
            print(
                f"[local-publisher] 配对码: {self.pair_code} "
                "(在发布确认页输入；一次性使用)",
                flush=True,
            )

    def _refresh_child(self) -> None:
        if self.child is None:
            return
        code = self.child.poll()
        if code is None:
            return
        self.last_exit_code = code
        self.last_error = (
            "发布器进程已退出；如果令牌已撤销，请重新登记并配对"
            if code != 0
            else "发布器进程已结束"
        )
        self.child = None
        self.token = None
        self.control_token = None
        self.runner_name = None
        self.pair_code = f"{secrets.randbelow(1_000_000):06d}"
        print(f"[local-publisher] runner exited with code {code}", flush=True)
        self._print_pair_code()

    def health(self) -> dict:
        with self.lock:
            self._refresh_child()
            running = self.child is not None and self.child.poll() is None
            return {
                "status": "ok",
                "paired": running and bool(self.token),
                "running": running,
                "pair_required": not running,
                "last_exit_code": self.last_exit_code,
                "last_error": self.last_error,
            }

    def pair(self, payload: dict) -> dict:
        code = str(payload.get("pair_code") or "")
        token = str(payload.get("token") or "")
        api_base = str(payload.get("api_base_url") or _api_base()).rstrip("/")
        with self.lock:
            self._refresh_child()
            if self.child is not None and self.child.poll() is None:
                raise AgentError(409, "already_paired", "本机发布器已配对并运行")
            if not self.pair_code or not hmac.compare_digest(code, self.pair_code):
                self.failed_pair_attempts += 1
                if self.failed_pair_attempts >= PAIR_ATTEMPTS:
                    self.pair_code = f"{secrets.randbelow(1_000_000):06d}"
                    self.failed_pair_attempts = 0
                    self._print_pair_code()
                raise AgentError(403, "bad_pair_code", "配对码无效")
            if not token:
                raise AgentError(422, "token_required", "缺少发布器令牌")
            try:
                runner_name = self.token_validator(token, api_base)
            except AgentError:
                raise
            except Exception as exc:  # network/config failure, no token echoed
                raise AgentError(401, "invalid_token", "无法验证发布器令牌") from exc
            child = self.launcher(token, api_base)
            self.token = token
            self.control_token = secrets.token_urlsafe(24)
            self.runner_name = runner_name
            self.child = child
            self.last_exit_code = None
            self.last_error = None
            self.failed_pair_attempts = 0
            self.pair_code = None
            print("[local-publisher] paired; runner loop started", flush=True)
            return {
                "status": "paired",
                "runner_name": runner_name,
                "control_token": self.control_token,
                "pid": child.pid,
            }

    def unpair(self, control_token: str) -> dict:
        with self.lock:
            if not self.control_token or not hmac.compare_digest(
                control_token, self.control_token
            ):
                raise AgentError(403, "bad_control_token", "配对控制令牌无效")
            self._stop_child()
            self.token = None
            self.control_token = None
            self.runner_name = None
            self.last_error = "已停止本机发布器"
            self.pair_code = f"{secrets.randbelow(1_000_000):06d}"
            self._print_pair_code()
            return {"status": "unpaired"}

    def _stop_child(self) -> None:
        if self.child is None:
            return
        child = self.child
        self.child = None
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()

    def stop(self) -> None:
        with self.lock:
            self._stop_child()

    def status(self) -> dict:
        return self.health()

    def check(self, payload: dict) -> dict:
        platform = str(payload.get("platform") or "")
        external_account_id = str(payload.get("external_account_id") or "")
        if not platform or not external_account_id:
            raise AgentError(422, "bad_check", "缺少平台或账号外部 ID")
        return self.checker(platform, external_account_id)


class AgentRequestHandler(BaseHTTPRequestHandler):
    server_version = "LocalPublisherAgent/1.0"

    def log_message(self, fmt: str, *args) -> None:
        # Paths never carry the token; keep a minimal audit line anyway.
        status = args[-1] if args else ""
        print(f"[local-publisher] {self.command} {self.path} -> {status}", flush=True)

    def _origin(self) -> str | None:
        return self.headers.get("Origin")

    def _origin_allowed(self) -> bool:
        origin = self._origin()
        return origin is None or origin in self.server.allowed_origins

    def _loopback(self) -> bool:
        return self.client_address[0] in {"127.0.0.1", "::1"}

    def _cors(self) -> None:
        origin = self._origin()
        if origin and origin in self.server.allowed_origins:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Agent-Control")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        if not (self.headers.get("Content-Type") or "").lower().startswith(
            "application/json"
        ):
            raise AgentError(415, "json_required", "请求必须使用 application/json")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError as exc:
            raise AgentError(400, "bad_length", "请求长度无效") from exc
        if length <= 0 or length > MAX_BODY_BYTES:
            raise AgentError(413, "bad_length", "请求体为空或过大")
        try:
            data = json.loads(self.rfile.read(length))
        except ValueError as exc:
            raise AgentError(400, "bad_json", "请求不是有效 JSON") from exc
        if not isinstance(data, dict):
            raise AgentError(400, "bad_json", "请求必须是对象")
        return data

    def _guard(self) -> None:
        if not self._loopback():
            raise AgentError(403, "loopback_only", "仅允许本机访问")
        if not self._origin_allowed():
            raise AgentError(403, "bad_origin", "来源不在允许列表")

    def do_OPTIONS(self) -> None:  # noqa: N802
        try:
            self._guard()
        except AgentError as exc:
            self._send(exc.status, {"error": exc.code, "detail": str(exc)})
            return
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        try:
            self._guard()
            if self.path == "/health":
                self._send(200, self.server.state.health())
            elif self.path == "/status":
                self._send(200, self.server.state.status())
            else:
                self._send(404, {"error": "not_found"})
        except AgentError as exc:
            self._send(exc.status, {"error": exc.code, "detail": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        try:
            self._guard()
            if self.path == "/pair":
                self._send(200, self.server.state.pair(self._read_json()))
            elif self.path == "/unpair":
                control = self.headers.get("X-Agent-Control") or ""
                self._send(200, self.server.state.unpair(control))
            elif self.path == "/check":
                self._send(200, self.server.state.check(self._read_json()))
            else:
                self._send(404, {"error": "not_found"})
        except AgentError as exc:
            self._send(exc.status, {"error": exc.code, "detail": str(exc)})
        except Exception:
            # Never include exception text here: it could contain request data.
            self._send(500, {"error": "agent_failure", "detail": "本机发布器内部错误"})


class AgentHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, state: AgentState) -> None:
        super().__init__(address, AgentRequestHandler)
        self.state = state
        self.allowed_origins = allowed_origins()


def serve(port: int = DEFAULT_AGENT_PORT, pair_code: str | None = None) -> None:
    state = AgentState(pair_code=pair_code)
    try:
        server = AgentHTTPServer(("127.0.0.1", port), state)
    except OSError as exc:
        raise SystemExit(
            f"无法监听 127.0.0.1:{port}，端口可能已被占用：{exc}"
        ) from exc
    state._print_pair_code()
    print(
        f"[local-publisher] agent listening on http://127.0.0.1:{port} "
        "(loopback only)",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("[local-publisher] stopping agent", flush=True)
    finally:
        state.stop()
        server.server_close()
