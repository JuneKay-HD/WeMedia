"""Local publish runner CLI (deterministic fake mode + operator reporting).

The real desktop browser adapters are not part of this repository yet. This
CLI exercises the server protocol end to end and can report operator-observed
results for a job claimed by a registered local runner. It never receives or
transmits platform cookies or passwords.
"""

import argparse
import json
import os
import threading
import time
from uuid import uuid4

import httpx

from app.services.local_publisher.accounts import AccountMapError, load_account_map
from app.services.local_publisher.executor import LocalPublishExecutor
from app.services.local_publisher.outcome import ExecutionOutcome


def _base_url() -> str:
    return os.environ.get("APP_API_BASE_URL", "http://localhost:8000/api/v1").rstrip("/")


def _headers() -> dict:
    token = os.environ.get("APP_LOCAL_RUNNER_TOKEN", "")
    if not token:
        raise SystemExit("APP_LOCAL_RUNNER_TOKEN is required")
    return {"X-Local-Runner-Token": token}


def _client() -> httpx.Client:
    return httpx.Client(base_url=_base_url(), headers=_headers(), timeout=60.0)


def _heartbeat_loop(stop: threading.Event, *, interval: float = 30.0) -> None:
    """Keep the runner online while a long browser upload occupies the loop.

    ``run-loop`` executes the upstream ``sau`` command synchronously, so it
    cannot call ``/claim`` (which also refreshes the heartbeat) during an
    upload. Without this thread the server sees a runner that is actively
    uploading as offline after 90 seconds, and the offline-owner recovery can
    mark a live job RECONCILING. The thread uses its own client so it never
    races the report requests on another connection.
    """
    try:
        with _client() as client:
            while not stop.wait(interval):
                try:
                    client.post("/publishing/local-runners/heartbeat")
                except Exception:
                    # A transient server error must not kill the upload. The
                    # next tick retries; claim/report still own real errors.
                    pass
    except Exception:
        pass


def _claim(client: httpx.Client) -> dict | None:
    response = client.post("/publishing/local-runners/claim")
    if response.status_code == 204:
        return None
    response.raise_for_status()
    return response.json()


def _report(client: httpx.Client, job_id: str, payload: dict) -> dict:
    response = client.post(
        f"/publishing/local-runners/jobs/{job_id}/report", json=payload
    )
    response.raise_for_status()
    return response.json()


def command_heartbeat(_args) -> None:
    with _client() as client:
        response = client.post("/publishing/local-runners/heartbeat")
        response.raise_for_status()
        print(json.dumps(response.json(), ensure_ascii=False, indent=2))


def _report_outcome(client: httpx.Client, claim: dict, outcome: ExecutionOutcome) -> dict:
    payload = {
        "lease_token": claim["lease_token"],
        "status": outcome.status,
        "external_post_id": outcome.external_post_id,
        "external_url": outcome.external_url,
        "evidence": outcome.evidence,
        "error": outcome.error,
        "report_id": uuid4().hex,
    }
    return _report(client, claim["job_id"], payload)


def command_run_once(args, *, quiet_empty: bool = False) -> None:
    # Validate local configuration before claiming: a missing/BOM-corrupted
    # account map is a runner setup error and must not burn a queued job.
    account_map = None
    if not args.fake:
        try:
            account_map = load_account_map()
        except AccountMapError as exc:
            print(
                json.dumps(
                    {"status": "CONFIG_ERROR", "error": str(exc)},
                    ensure_ascii=False,
                )
            )
            raise SystemExit(2) from exc
    with _client() as client:
        try:
            claim = _claim(client)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 401:
                print(
                    json.dumps(
                        {"status": "AUTH_REQUIRED", "error": "发布器令牌已失效或已撤销"},
                        ensure_ascii=False,
                    )
                )
                raise SystemExit(3) from exc
            raise
        if claim is None:
            if not quiet_empty:
                print("no queued local_browser job")
            return
        print(
            json.dumps(
                {
                    "job_id": claim["job_id"],
                    "plan_id": claim.get("plan_id"),
                    "platform": claim["platform"],
                    "content_kind": claim["content_kind"],
                    "ai_disclosure": claim.get("ai_disclosure"),
                },
                ensure_ascii=False,
            )
        )
        if args.fake:
            _report_outcome(
                client,
                claim,
                ExecutionOutcome(
                    "SUBMITTING", evidence={"mode": "deterministic_fake"}
                ),
            )
            external_id = f"fake-{uuid4().hex[:12]}"
            _report_outcome(
                client,
                claim,
                ExecutionOutcome(
                    "SUBMITTED",
                    external_post_id=external_id,
                    external_url=f"https://example.invalid/{external_id}",
                    evidence={"mode": "deterministic_fake", "verified": True},
                ),
            )
            final = _report_outcome(
                client,
                claim,
                ExecutionOutcome(
                    "PUBLISHED",
                    external_post_id=external_id,
                    external_url=f"https://example.invalid/{external_id}",
                    evidence={"mode": "deterministic_fake", "verified": True},
                ),
            )
            print(json.dumps({"job_id": claim["job_id"], "status": final["status"]}))
            return

        executor = LocalPublishExecutor(
            claim=claim,
            account_map=account_map,
            report=lambda outcome: _report_outcome(client, claim, outcome),
        )
        heartbeat_stop = threading.Event()
        heartbeat_thread = threading.Thread(
            target=_heartbeat_loop,
            args=(heartbeat_stop,),
            daemon=True,
            name="local-publisher-heartbeat",
        )
        heartbeat_thread.start()
        try:
            outcome = executor.run()
        except Exception as exc:  # report transport/lease failures
            print(
                json.dumps(
                    {"job_id": claim["job_id"], "error": str(exc)[:500]},
                    ensure_ascii=False,
                )
            )
            raise SystemExit(1) from exc
        finally:
            heartbeat_stop.set()
            heartbeat_thread.join(timeout=5)
        print(
            json.dumps(
                {
                    "job_id": claim["job_id"],
                    "status": outcome.status,
                    "external_post_id": outcome.external_post_id,
                    "error": outcome.error,
                    "evidence": outcome.evidence,
                },
                ensure_ascii=False,
            )
        )


def command_run_loop(args) -> None:
    while True:
        command_run_once(args, quiet_empty=True)
        time.sleep(args.interval)


def command_agent(args) -> None:
    from app.services.local_publisher.agent import serve

    serve(port=args.port, pair_code=args.pair_code)


def command_report(args) -> None:
    evidence = json.loads(args.evidence) if args.evidence else {}
    with _client() as client:
        job = _report(
            client,
            args.job_id,
            {
                "lease_token": args.lease_token,
                "status": args.status,
                "external_post_id": args.external_post_id,
                "external_url": args.external_url,
                "evidence": evidence,
                "error": args.error,
                "report_id": uuid4().hex,
            },
        )
    print(json.dumps({"job_id": job["id"], "status": job["status"]}, ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local publish runner CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    heartbeat = subparsers.add_parser("heartbeat")
    heartbeat.set_defaults(handler=command_heartbeat)

    run_once = subparsers.add_parser("run-once")
    run_once.add_argument(
        "--fake",
        action="store_true",
        help="complete a deterministic fake publish",
    )
    run_once.set_defaults(handler=command_run_once)

    run_loop = subparsers.add_parser("run-loop")
    run_loop.add_argument("--fake", action="store_true")
    run_loop.add_argument("--interval", type=float, default=5.0)
    run_loop.set_defaults(handler=command_run_loop)

    agent = subparsers.add_parser(
        "agent", help="loopback-only pairing agent that starts the runner loop"
    )
    agent.add_argument("--port", type=int, default=8765)
    agent.add_argument(
        "--pair-code",
        default=None,
        help="fixed pairing code (default: random, printed in this console)",
    )
    agent.set_defaults(handler=command_agent)

    report = subparsers.add_parser("report")
    report.add_argument("--job-id", required=True)
    report.add_argument("--lease-token", required=True)
    report.add_argument(
        "--status",
        required=True,
        choices=[
            "PROCESSING",
            "PUBLISHED",
            "RECONCILING",
            "AUTH_REQUIRED",
            "NEEDS_MANUAL_ACTION",
            "FAILED",
        ],
    )
    report.add_argument("--external-post-id")
    report.add_argument("--external-url")
    report.add_argument("--evidence", help="JSON object with redacted evidence")
    report.add_argument("--error")
    report.set_defaults(handler=command_report)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    args.handler(args)


if __name__ == "__main__":  # pragma: no cover - CLI entry
    main()
