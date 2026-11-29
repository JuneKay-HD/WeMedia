"""Analytics snapshots, import batches and insight reports.

Revision ID: 0006_analytics_insights
Revises: 0005_publish_hub
Create Date: 2026-10-29
"""

import sqlalchemy as sa
from alembic import op

revision = "0006_analytics_insights"
down_revision = "0005_publish_hub"
branch_labels = None
depends_on = None


def _existing_tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    tables = _existing_tables()

    if "import_batches" not in tables:
        op.create_table(
            "import_batches",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("workspace_id", sa.String(36), nullable=False),
            sa.Column("file_hash", sa.String(64), nullable=False),
            sa.Column("filename", sa.String(300), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("mapping", sa.JSON(), nullable=False),
            sa.Column("row_count", sa.Integer(), nullable=False),
            sa.Column("warnings", sa.JSON(), nullable=False),
            sa.Column("created_by", sa.String(36), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "workspace_id", "file_hash", name="uq_import_batch_file"
            ),
        )
        op.create_index("ix_import_batches_workspace_id", "import_batches", ["workspace_id"])

    if "metric_snapshots" not in tables:
        op.create_table(
            "metric_snapshots",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("workspace_id", sa.String(36), nullable=False),
            sa.Column("account_id", sa.String(36), nullable=False),
            sa.Column("external_post_id", sa.String(200), nullable=False),
            sa.Column("metric", sa.String(50), nullable=False),
            sa.Column("window", sa.String(20), nullable=False),
            sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("collected_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("source", sa.String(20), nullable=False),
            sa.Column("definition_version", sa.String(20), nullable=False),
            sa.Column("value", sa.Float(), nullable=True),
            sa.Column("unit", sa.String(20), nullable=False),
            sa.Column("value_kind", sa.String(20), nullable=False),
            sa.Column("availability_reason", sa.String(100), nullable=True),
            sa.Column("is_correction", sa.Boolean(), nullable=False),
            sa.Column("reverted", sa.Boolean(), nullable=False),
            sa.Column(
                "import_batch_id",
                sa.String(36),
                sa.ForeignKey("import_batches.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.UniqueConstraint(
                "account_id",
                "external_post_id",
                "metric",
                "window",
                "observed_at",
                "source",
                "definition_version",
                name="uq_metric_snapshot_key",
            ),
        )
        op.create_index(
            "ix_metric_snapshots_workspace_id", "metric_snapshots", ["workspace_id"]
        )
        op.create_index("ix_metric_snapshots_account_id", "metric_snapshots", ["account_id"])

    if "audience_snapshots" not in tables:
        op.create_table(
            "audience_snapshots",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("workspace_id", sa.String(36), nullable=False),
            sa.Column("account_id", sa.String(36), nullable=False),
            sa.Column("external_post_id", sa.String(200), nullable=False),
            sa.Column("granularity", sa.String(20), nullable=False),
            sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("source", sa.String(20), nullable=False),
            sa.Column("demographics", sa.JSON(), nullable=False),
            sa.Column("sample_size", sa.Integer(), nullable=True),
            sa.Column("availability_reason", sa.String(100), nullable=True),
            sa.UniqueConstraint(
                "account_id",
                "external_post_id",
                "granularity",
                "observed_at",
                "source",
                name="uq_audience_snapshot_key",
            ),
        )
        op.create_index(
            "ix_audience_snapshots_workspace_id", "audience_snapshots", ["workspace_id"]
        )
        op.create_index(
            "ix_audience_snapshots_account_id", "audience_snapshots", ["account_id"]
        )

    if "creator_preferences" not in tables:
        op.create_table(
            "creator_preferences",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("workspace_id", sa.String(36), nullable=False),
            sa.Column("key", sa.String(100), nullable=False),
            sa.Column("value", sa.JSON(), nullable=False),
            sa.Column("updated_by", sa.String(36), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("workspace_id", "key", name="uq_creator_preference_key"),
        )
        op.create_index(
            "ix_creator_preferences_workspace_id", "creator_preferences", ["workspace_id"]
        )

    if "insight_reports" not in tables:
        op.create_table(
            "insight_reports",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("workspace_id", sa.String(36), nullable=False),
            sa.Column("title", sa.String(300), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("provider", sa.String(30), nullable=False),
            sa.Column("evidence", sa.JSON(), nullable=False),
            sa.Column("suggestions", sa.JSON(), nullable=False),
            sa.Column("data_sufficient", sa.Boolean(), nullable=False),
            sa.Column("created_by", sa.String(36), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_insight_reports_workspace_id", "insight_reports", ["workspace_id"])


def downgrade() -> None:
    tables = _existing_tables()
    for table in (
        "insight_reports",
        "creator_preferences",
        "audience_snapshots",
        "metric_snapshots",
        "import_batches",
    ):
        if table in tables:
            op.drop_table(table)
