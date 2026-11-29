"""Metric definitions and CSV import with preview/confirm/revert.

CSV contract (UTF-8, header row):
  account_external_id, external_post_id, metric, window, observed_at, value
Optional columns: unit, value_kind, availability_reason, platform
Rows with an empty value are stored as NULL + availability_reason, never 0.
"""

import csv
import hashlib
import io
import math
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.analytics import ImportBatch, MetricSnapshot
from app.models.publish_hub import PublishedPost
from app.models.publishing import ContentVariant, PlatformAccount
from app.services.analytics.definitions import ALLOWED_METRICS, ALLOWED_WINDOWS, MAX_ROWS


class AnalyticsError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def parse_observed_at(raw: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise AnalyticsError("bad_timestamp", f"Unparseable observed_at: {raw!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


class ImportMixin:
    def __init__(self, session: Session) -> None:
        self.session = session

    # --- import --------------------------------------------------------------

    def preview_import(
        self, workspace_id: str, user_id: str, *, filename: str, content: bytes
    ) -> ImportBatch:
        file_hash = hashlib.sha256(content).hexdigest()
        existing = self.session.execute(
            select(ImportBatch).where(
                ImportBatch.workspace_id == workspace_id,
                ImportBatch.file_hash == file_hash,
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise AnalyticsError("duplicate_file", "This exact file was already imported")

        rows, warnings = self._parse_rows(content)
        batch = ImportBatch(
            id=str(uuid4()),
            workspace_id=workspace_id,
            file_hash=file_hash,
            filename=filename[:300],
            status="previewed",
            mapping={"rows": rows},
            row_count=len(rows),
            warnings=warnings,
            created_by=user_id,
        )
        self.session.add(batch)
        self.session.flush()
        return batch

    def _parse_rows(self, content: bytes) -> tuple[list[dict], list[str]]:
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise AnalyticsError("bad_encoding", "CSV must be UTF-8") from exc
        reader = csv.DictReader(io.StringIO(text))
        required = {
            "account_external_id",
            "external_post_id",
            "metric",
            "window",
            "observed_at",
            "value",
        }
        if not reader.fieldnames or not required <= set(reader.fieldnames):
            raise AnalyticsError("bad_header", f"CSV header must include {sorted(required)}")
        rows: list[dict] = []
        warnings: list[str] = []
        for index, raw in enumerate(reader, start=2):
            if index - 1 > MAX_ROWS:
                raise AnalyticsError("too_many_rows", f"CSV exceeds {MAX_ROWS} rows")
            metric = (raw.get("metric") or "").strip()
            window = (raw.get("window") or "").strip()
            if metric not in ALLOWED_METRICS:
                warnings.append(f"line {index}: unknown metric {metric!r}, skipped")
                continue
            if window not in ALLOWED_WINDOWS:
                warnings.append(f"line {index}: unknown window {window!r}, skipped")
                continue
            value_raw = (raw.get("value") or "").strip()
            value: float | None
            if value_raw == "":
                value = None
            else:
                try:
                    value = float(value_raw)
                except ValueError:
                    warnings.append(f"line {index}: non-numeric value, skipped")
                    continue
            if value is not None and not math.isfinite(value):
                warnings.append(f"line {index}: non-finite value, skipped")
                continue
            numerator = (raw.get("numerator") or "").strip()
            denominator = (raw.get("denominator") or "").strip()
            try:
                numerator = float(numerator) if numerator else None
                denominator = float(denominator) if denominator else None
                if any(v is not None and not math.isfinite(v) for v in [numerator, denominator]):
                    raise ValueError("non-finite weight")
            except (ValueError, AnalyticsError):
                warnings.append(f"line {index}: invalid timestamp/weight, skipped")
                continue
            rows.append(
                {
                    "account_external_id": (raw.get("account_external_id") or "").strip(),
                    "external_post_id": (raw.get("external_post_id") or "").strip(),
                    "platform": (raw.get("platform") or "").strip() or None,
                    "content_kind": (raw.get("content_kind") or "").strip() or None,
                    "published_at": (raw.get("published_at") or "").strip() or None,
                    "definition_version": (raw.get("definition_version") or "v1").strip(),
                    "numerator": numerator,
                    "denominator": denominator,
                    "metric": metric,
                    "window": window,
                    "observed_at": raw.get("observed_at") or "",
                    "value": value,
                    "unit": (raw.get("unit") or "count").strip(),
                    "value_kind": (raw.get("value_kind") or "cumulative").strip(),
                    "availability_reason": (raw.get("availability_reason") or "").strip() or None,
                }
            )
        return rows, warnings

    def confirm_import(self, workspace_id: str, batch_id: str) -> int:
        batch = self.session.get(ImportBatch, batch_id)
        if batch is None or batch.workspace_id != workspace_id:
            raise AnalyticsError("not_found", "Import batch not found")
        if batch.status == "confirmed":
            return 0
        if batch.status == "reverted":
            raise AnalyticsError("reverted", "Reverted batches cannot be re-confirmed")

        accounts = {
            (a.platform, a.external_account_id): a
            for a in self.session.execute(
                select(PlatformAccount).where(PlatformAccount.workspace_id == workspace_id)
            ).scalars()
        }
        by_external_id = {}
        for account in accounts.values():
            by_external_id.setdefault(account.external_account_id, []).append(account)

        inserted = 0
        warnings = list(batch.warnings)
        for row in batch.mapping["rows"]:
            candidates = by_external_id.get(row["account_external_id"], [])
            if row.get("platform"):
                candidates = [a for a in candidates if a.platform == row["platform"]]
            account = candidates[0] if len(candidates) == 1 else None
            if account is None:
                warnings.append(f"skipped: unknown account {row['account_external_id']}")
                continue
            post = self.session.scalar(
                select(PublishedPost).where(
                    PublishedPost.workspace_id == workspace_id,
                    PublishedPost.account_id == account.id,
                    PublishedPost.external_post_id == row["external_post_id"],
                )
            )
            variant = (
                self.session.get(ContentVariant, post.variant_id)
                if post and post.variant_id
                else None
            )
            snapshot = MetricSnapshot(
                id=str(uuid4()),
                workspace_id=workspace_id,
                account_id=account.id,
                external_post_id=row["external_post_id"],
                metric=row["metric"],
                window=row["window"],
                observed_at=parse_observed_at(row["observed_at"]),
                source="import",
                definition_version=row.get("definition_version", "v1"),
                platform=account.platform,
                content_kind=variant.content_kind
                if variant
                else (
                    row.get("content_kind")
                    if row.get("content_kind") in {"article", "image_post", "short_video"}
                    else None
                ),
                published_at=post.published_at
                if post
                else (parse_observed_at(row["published_at"]) if row.get("published_at") else None),
                numerator=row.get("numerator"),
                denominator=row.get("denominator"),
                value=row["value"],
                unit=row["unit"],
                value_kind=row["value_kind"],
                availability_reason=row["availability_reason"]
                or ("missing_permission" if row["value"] is None else None),
                import_batch_id=batch.id,
            )
            identity = [
                "account_id",
                "external_post_id",
                "metric",
                "window",
                "observed_at",
                "source",
                "definition_version",
                "unit",
                "value_kind",
            ]
            previous = self.session.scalar(
                select(MetricSnapshot).where(
                    *(getattr(MetricSnapshot, key) == getattr(snapshot, key) for key in identity)
                )
            )
            if previous is not None:
                if not previous.reverted and (
                    previous.value,
                    previous.numerator,
                    previous.denominator,
                ) == (snapshot.value, snapshot.numerator, snapshot.denominator):
                    warnings.append(
                        f"duplicate observation: {snapshot.external_post_id}/{snapshot.metric}"
                    )
                    continue
                raise AnalyticsError(
                    "snapshot_conflict",
                    "Conflicting observation; use a new observation timestamp "
                    "or definition version",
                )
            self.session.add(snapshot)
            inserted += 1
        batch.status = "confirmed"
        batch.warnings = warnings
        self.session.flush()
        return inserted

    def revert_import(self, workspace_id: str, batch_id: str) -> int:
        batch = self.session.get(ImportBatch, batch_id)
        if batch is None or batch.workspace_id != workspace_id:
            raise AnalyticsError("not_found", "Import batch not found")
        if batch.status != "confirmed":
            raise AnalyticsError("not_confirmed", "Only confirmed batches can be reverted")
        snapshots = self.session.execute(
            select(MetricSnapshot).where(MetricSnapshot.import_batch_id == batch.id)
        ).scalars()
        count = 0
        for snapshot in snapshots:
            snapshot.reverted = True
            count += 1
        batch.status = "reverted"
        self.session.flush()
        return count
