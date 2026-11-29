"""Latest observations and strictly homogeneous aggregations."""

import math
from collections import defaultdict

from sqlalchemy import select

from app.models.analytics import MetricSnapshot
from app.services.analytics.definitions import CALCULATION_VERSION, MetricGroup


def filter_dict(filters):
    if filters is None:
        return {}
    return filters.model_dump(exclude_none=True) if hasattr(filters, "model_dump") else filters


class QueryMixin:
    def latest_snapshots(self, workspace_id, *, metric=None, filters=None):
        query = select(MetricSnapshot).where(
            MetricSnapshot.workspace_id == workspace_id, MetricSnapshot.reverted.is_(False)
        )
        for name, value in filter_dict(filters).items():
            query = query.where(getattr(MetricSnapshot, name) == value)
        if metric:
            query = query.where(MetricSnapshot.metric == metric)
        query = query.order_by(
            MetricSnapshot.observed_at.desc(),
            MetricSnapshot.collected_at.desc(),
            MetricSnapshot.id.desc(),
        )
        latest, seen = [], set()
        for row in self.session.scalars(query):
            key = (row.account_id, row.external_post_id, MetricGroup.of(row))
            if key not in seen:
                seen.add(key)
                latest.append(row)
        return latest

    def overview(self, workspace_id, filters=None):
        latest = self.latest_snapshots(workspace_id, filters=filters)
        grouped = defaultdict(list)
        for row in latest:
            grouped[MetricGroup.of(row)].append(row)
        groups, totals, missing = [], {}, {}
        for key, rows in grouped.items():
            valid = [r for r in rows if r.value is not None and math.isfinite(r.value)]
            value, reason = None, None
            if key.value_kind == "cumulative":
                value = sum(r.value for r in valid) if valid else None
            elif key.value_kind == "rate":
                if rows and all(
                    r.value is not None
                    and r.numerator is not None
                    and r.denominator is not None
                    and math.isfinite(r.numerator)
                    and math.isfinite(r.denominator)
                    and r.denominator > 0
                    and 0 <= r.numerator <= r.denominator
                    for r in rows
                ):
                    ratio = sum(r.numerator for r in rows) / sum(r.denominator for r in rows)
                    value = (
                        ratio * (100 if key.unit == "percent" else 1)
                        if key.unit in {"percent", "ratio"}
                        else None
                    )
                if value is None:
                    reason = "valid_numerator_denominator_required"
            else:
                reason = "instant_values_not_additive"
            count = len(rows) - len(valid)
            missing[key.metric] = missing.get(key.metric, 0) + count
            groups.append(
                {
                    **key.as_dict(),
                    "value": value,
                    "missing_count": count,
                    "sample_size": len(rows),
                    "availability_reason": reason,
                    "comparable": key.platform is not None
                    and key.content_kind is not None
                    and all(r.published_at is not None for r in rows),
                }
            )
        # Compatibility only when one homogeneous group exists for the metric.
        for group in groups:
            if (
                group["value"] is not None
                and sum(g["metric"] == group["metric"] for g in groups) == 1
            ):
                totals[group["metric"]] = group["value"]
        return {
            "groups": groups,
            "totals": totals,
            "missing_counts": missing,
            "snapshot_count": len(latest),
            "calculation_version": CALCULATION_VERSION,
            "note": "按平台/类型/定义/窗口/单位分组；未知元数据不参与比较；缺失保持 NULL。",
        }
