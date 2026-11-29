"""Product grouping rules, not statistical significance tests."""

from dataclasses import asdict, dataclass

ALLOWED_METRICS = {
    "views",
    "reads",
    "impressions",
    "likes",
    "comments",
    "shares",
    "favorites",
    "followers",
    "completion_rate",
}
ALLOWED_WINDOWS = {"1h", "24h", "7d", "30d", "lifetime"}
MAX_ROWS = 10_000
CALCULATION_VERSION = "comparable-v2"


@dataclass(frozen=True)
class MetricGroup:
    platform: str | None
    content_kind: str | None
    metric: str
    definition_version: str
    window: str
    unit: str
    value_kind: str

    @classmethod
    def of(cls, snapshot):
        return cls(*(getattr(snapshot, name) for name in cls.__dataclass_fields__))

    def as_dict(self):
        return asdict(self)
