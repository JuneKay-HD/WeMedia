"""Compatibility exports for the split analytics service."""

from app.services.analytics.definitions import ALLOWED_METRICS, ALLOWED_WINDOWS, MAX_ROWS
from app.services.analytics.imports import AnalyticsError, ImportMixin, parse_observed_at
from app.services.analytics.queries import QueryMixin

__all__ = [
    "AnalyticsError",
    "AnalyticsService",
    "parse_observed_at",
    "ALLOWED_METRICS",
    "ALLOWED_WINDOWS",
    "MAX_ROWS",
]


class AnalyticsService(ImportMixin, QueryMixin):
    pass
