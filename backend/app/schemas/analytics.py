"""Schemas for analytics imports, snapshots and insight reports."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ImportPreviewRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    filename: str
    status: str
    row_count: int
    warnings: list[str]
    created_at: datetime


class ImportPreviewResponse(BaseModel):
    batch: ImportPreviewRead
    sample_rows: list[dict]


class ImportConfirmResponse(BaseModel):
    batch_id: str
    inserted: int
    warnings: list[str]


class ImportRevertResponse(BaseModel):
    batch_id: str
    reverted: int


class AnalyticsFilter(BaseModel):
    platform: str | None = None
    content_kind: str | None = None
    metric: str | None = None
    definition_version: str | None = None
    window: str | None = None
    unit: str | None = None
    value_kind: str | None = None


class OverviewResponse(BaseModel):
    groups: list[dict] = Field(default_factory=list)
    calculation_version: str = '' 
    totals: dict[str, float]
    missing_counts: dict[str, int]
    snapshot_count: int
    note: str


class PreferenceUpdate(BaseModel):
    value: dict = Field(default_factory=dict)


class ReportRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    status: str
    provider: str
    evidence: dict
    suggestions: list[dict]
    data_sufficient: bool
    created_at: datetime


class FeedbackRequest(BaseModel):
    decision: str = Field(pattern="^(adopted|modified|rejected)$")
    modified_text: str | None = Field(default=None, max_length=2000)
