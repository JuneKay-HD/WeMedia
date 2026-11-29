"""Celery application factory.

Celery is optional: the single-process fallback (BackgroundTasks + in-process
relay) is used when no broker URL is configured. With ``APP_BROKER_URL`` set,
the API writes to the transactional outbox and the scheduler relays events to
the broker; workers then execute the same application services the in-process
fallback calls.

``celery_app`` stays importable as ``None`` when Celery or the broker is not
configured, so no module may assume a live app at import time.
"""

from __future__ import annotations

from typing import Any

from app.core.config import get_settings

TASK_QUEUES: dict[str, str] = {
    "content.execute_workflow": "content",
    "publishing.execute_job": "publishing",
    "publishing.reconcile_job": "publishing",
    "analytics.sync": "analytics",
}


def _build_app() -> Any | None:
    settings = get_settings()
    if not settings.app_broker_url:
        return None
    try:
        from celery import Celery
    except ImportError:  # pragma: no cover - optional deployment dependency
        raise RuntimeError('Broker configured but Celery is not installed')
    app = Celery(
        "ai_content_agent",
        broker=settings.app_broker_url,
        backend=settings.app_result_backend or None,
    )
    app.conf.update(
        task_default_queue=settings.app_worker_default_queue,
        task_queues={
            queue: {"exchange": queue, "routing_key": queue}
            for queue in {"content", "media", "publishing", "analytics", "dead_letter"}
        },
        task_routes={name: {"queue": queue} for name, queue in TASK_QUEUES.items()},
        task_acks_late=True,  # worker loss redelivers; business claims fence duplicates
        worker_prefetch_multiplier=1,  # media concurrency is capped at the worker
        task_ignore_result=True,
        task_reject_on_worker_lost=True,
        broker_connection_retry_on_startup=True,
    )
    from app.workers.tasks import consume_event
    app.task(name='events.consume', acks_late=True, reject_on_worker_lost=True)(consume_event)
    return app


def get_celery_app() -> Any | None:
    return _build_app()


celery_app = get_celery_app()
