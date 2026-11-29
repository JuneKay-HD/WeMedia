"""Explicit production requirements; no silent broker fallback."""
from importlib.util import find_spec

from app.core.config import get_settings


def validate_runtime(settings=None):
    settings = settings or get_settings()
    if settings.app_env == 'production':
        if not settings.app_database_url.startswith('postgresql') or not settings.app_broker_url:
            raise RuntimeError('Production requires PostgreSQL and APP_BROKER_URL')
    if settings.app_broker_url and find_spec('celery') is None:
        raise RuntimeError('Broker configured but Celery is missing; install .[worker]')


def local_dispatch_enabled():
    return not get_settings().app_broker_url and get_settings().app_env != 'production'
