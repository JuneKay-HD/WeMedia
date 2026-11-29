"""Insight reports: deterministic evidence first, then interpretation.

Rules:
- Below the comparability threshold (>=10 posts of same platform+kind in the
  window, >=3 per group) the report states "数据不足" and only suggests
  collection actions.
- Every suggestion carries evidence_refs (snapshot ids), sample_size,
  window, coverage and limitations. Correlation is phrased as "值得测试".
- Feedback is tracked per suggestion; only adopted/modified suggestions are
  exposed to the planner via adopted_insights(). Feedback never publishes.
"""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.models.analytics import AudienceSnapshot
from app.models.insight import CreatorPreference, InsightReport

MIN_POSTS = 10


class InsightError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class InsightService:
    def __init__(self, session: Session) -> None:
        self.session = session

    # --- preferences -----------------------------------------------------------

    def set_preference(
        self, workspace_id: str, user_id: str, key: str, value: dict
    ) -> CreatorPreference:
        preference = self.session.execute(
            select(CreatorPreference).where(
                CreatorPreference.workspace_id == workspace_id,
                CreatorPreference.key == key,
            )
        ).scalar_one_or_none()
        if preference is None:
            preference = CreatorPreference(
                id=str(uuid4()),
                workspace_id=workspace_id,
                key=key,
                value=value,
                updated_by=user_id,
            )
            self.session.add(preference)
        else:
            preference.value = value
            preference.updated_by = user_id
            preference.updated_at = datetime.now(UTC)
        self.session.flush()
        return preference

    def get_preferences(self, workspace_id: str) -> dict[str, dict]:
        preferences = self.session.execute(
            select(CreatorPreference).where(CreatorPreference.workspace_id == workspace_id)
        ).scalars()
        return {p.key: p.value for p in preferences}

    # --- evidence --------------------------------------------------------------

    def build_evidence(
        self, workspace_id: str, filters=None, *, scope_post_count=None, comparison_groups=None
    ) -> dict:
        from collections import defaultdict

        from app.services.analytics import AnalyticsService
        from app.services.analytics.definitions import CALCULATION_VERSION, MetricGroup
        from app.services.analytics.queries import filter_dict

        snapshots = AnalyticsService(self.session).latest_snapshots(workspace_id, filters=filters)
        aggregations = AnalyticsService(self.session).overview(workspace_id, filters=filters)[
            "groups"
        ]
        valid_rate_groups = {
            tuple(g[name] for name in MetricGroup.__dataclass_fields__)
            for g in aggregations
            if g["value"] is not None
        }
        grouped = defaultdict(list)
        for row in snapshots:
            if (
                row.platform
                and row.content_kind in {"article", "image_post", "short_video"}
                and row.published_at is not None
                and row.value is not None
            ):
                key = MetricGroup.of(row)
                if (
                    row.value_kind == "rate"
                    and tuple(key.as_dict().values()) not in valid_rate_groups
                ):
                    continue
                grouped[key].append(row)
        groups = []
        eligible = set()
        for key, rows in grouped.items():
            posts = {(r.account_id, r.external_post_id) for r in rows}
            eligible.update(posts)
            sizes = {
                name: len(posts & set(members))
                for name, members in (comparison_groups or {}).items()
            }
            members = [set(m) for m in (comparison_groups or {}).values()]
            disjoint = all(not (a & b) for i, a in enumerate(members) for b in members[i + 1 :])
            groups.append(
                {
                    **key.as_dict(),
                    "sample_size": len(posts),
                    "data_sufficient": len(posts) >= MIN_POSTS,
                    "comparison_sufficient": len(posts) >= MIN_POSTS
                    and len(sizes) >= 2
                    and min(sizes.values()) >= 3
                    and disjoint,
                    "comparison_sizes": sizes,
                    "snapshot_ids": [r.id for r in rows],
                }
            )
        audiences = self.session.scalar(
            select(AudienceSnapshot.id)
            .where(AudienceSnapshot.workspace_id == workspace_id)
            .limit(1)
        )
        return {
            "post_count": len(eligible),
            "snapshot_count": len(snapshots),
            "snapshot_ids": [r.id for r in snapshots],
            "groups": groups,
            "audience_available": audiences is not None,
            "data_sufficient": any(g["data_sufficient"] for g in groups),
            "coverage": len(eligible) / scope_post_count
            if scope_post_count and scope_post_count >= len(eligible)
            else None,
            "scope_post_count": scope_post_count,
            "filters": filter_dict(filters),
            "calculation_version": CALCULATION_VERSION,
            "threshold": "同组至少10篇、比较组各至少3篇是产品门槛，不代表统计显著性",
            "limitations": [
                "未知类型/发布时间不参与比较",
                "未定义比较组，不生成组间结论",
                "范围作品总数未知时覆盖率为 null",
            ],
            "collected_at": datetime.now(UTC).isoformat(),
        }

    # --- reports ---------------------------------------------------------------

    def generate_report(self, workspace_id: str, user_id: str, filters=None) -> InsightReport:
        evidence = self.build_evidence(workspace_id, filters=filters)
        suggestions: list[dict] = []
        if not evidence["data_sufficient"]:
            suggestions.append(
                {
                    "suggestion_id": str(uuid4()),
                    "text": (
                        f"当前仅有 {evidence['post_count']} 篇作品数据，"
                        f"低于可比门槛（{MIN_POSTS} 篇）。建议先持续回收指标快照，"
                        "暂不做跨内容对比结论。"
                    ),
                    "evidence_refs": evidence["snapshot_ids"][:5],
                    "sample_size": evidence["post_count"],
                    "window": "lifetime",
                    "coverage": evidence["coverage"],
                    "limitations": "样本不足，不输出因果或相关结论。",
                    "feedback": "pending",
                }
            )
        else:
            for group in evidence["groups"]:
                if not group["data_sufficient"]:
                    continue
                suggestions.append(
                    {
                        "suggestion_id": str(uuid4()),
                        "text": (
                            "同组达到10篇的产品门槛；尚未定义各至少3篇的比较组，"
                            "请先补充分组方案。不能据此声称统计显著或因果关系。"
                        ),
                        "evidence_refs": group["snapshot_ids"],
                        "sample_size": group["sample_size"],
                        "window": group["window"],
                        "group": {
                            k: group[k]
                            for k in [
                                "platform",
                                "content_kind",
                                "metric",
                                "definition_version",
                                "unit",
                                "value_kind",
                            ]
                        },
                        "coverage": evidence["coverage"],
                        "limitations": evidence["limitations"],
                        "feedback": "pending",
                    }
                )
        if not evidence["audience_available"]:
            suggestions.append(
                {
                    "suggestion_id": str(uuid4()),
                    "text": "暂无受众画像快照，受众相关建议不可用；请导入平台后台的聚合画像。",
                    "evidence_refs": [],
                    "sample_size": 0,
                    "window": "lifetime",
                    "coverage": None,
                    "limitations": "无受众数据，不做任何画像推断。",
                    "feedback": "pending",
                }
            )

        report = InsightReport(
            id=str(uuid4()),
            workspace_id=workspace_id,
            title="流量与受众分析报告",
            status="ready",
            provider="deterministic",
            evidence=evidence,
            suggestions=suggestions,
            data_sufficient=evidence["data_sufficient"],
            created_by=user_id,
        )
        self.session.add(report)
        self.session.flush()
        return report

    def get_report(self, workspace_id: str, report_id: str) -> InsightReport | None:
        report = self.session.get(InsightReport, report_id)
        if report is None or report.workspace_id != workspace_id:
            return None
        return report

    def list_reports(self, workspace_id: str) -> list[InsightReport]:
        return list(
            self.session.execute(
                select(InsightReport)
                .where(InsightReport.workspace_id == workspace_id)
                .order_by(InsightReport.created_at.desc())
            ).scalars()
        )

    def submit_feedback(
        self,
        workspace_id: str,
        report_id: str,
        suggestion_id: str,
        decision: str,
        modified_text: str | None = None,
    ) -> dict:
        report = self.get_report(workspace_id, report_id)
        if report is None:
            raise InsightError("not_found", "Report not found")
        if decision not in {"adopted", "modified", "rejected"}:
            raise InsightError("bad_decision", "Decision must be adopted/modified/rejected")
        if decision == "modified" and not modified_text:
            raise InsightError("modified_text_required", "Modified decision requires text")

        suggestions = list(report.suggestions)
        for suggestion in suggestions:
            if suggestion["suggestion_id"] == suggestion_id:
                suggestion["feedback"] = decision
                if modified_text:
                    suggestion["modified_text"] = modified_text
                report.suggestions = suggestions
                flag_modified(report, "suggestions")
                self.session.flush()
                return suggestion
        raise InsightError("suggestion_not_found", "Suggestion not found in report")

    def adopted_insights(self, workspace_id: str) -> list[dict]:
        """Only adopted/modified suggestions feed the planner."""
        reports = self.list_reports(workspace_id)
        adopted: list[dict] = []
        for report in reports:
            for suggestion in report.suggestions:
                if suggestion["feedback"] in {"adopted", "modified"}:
                    adopted.append(
                        {
                            "text": suggestion.get("modified_text") or suggestion["text"],
                            "evidence_refs": suggestion["evidence_refs"],
                            "report_id": report.id,
                        }
                    )
        return adopted
