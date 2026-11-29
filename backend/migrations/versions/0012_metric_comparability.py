"""Metric comparability metadata; legacy unknowns stay NULL."""

import sqlalchemy as sa
from alembic import op

revision = "0012_metric_comparability"
down_revision = "0011_publish_receipts"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("metric_snapshots") as batch:
        batch.add_column(sa.Column("platform", sa.String(30), nullable=True))
        batch.add_column(sa.Column("content_kind", sa.String(20), nullable=True))
        batch.add_column(sa.Column("published_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("numerator", sa.Float(), nullable=True))
        batch.add_column(sa.Column("denominator", sa.Float(), nullable=True))
        batch.drop_constraint("uq_metric_snapshot_key", type_="unique")
        batch.create_unique_constraint(
            "uq_metric_snapshot_key",
            [
                "account_id",
                "external_post_id",
                "metric",
                "window",
                "observed_at",
                "source",
                "definition_version",
                "unit",
                "value_kind",
            ],
        )


def downgrade():
    # Destructive: only rehearse on isolated copies. New grouping identities may
    # conflict with the old unique key; downgrade fails rather than dropping data.
    with op.batch_alter_table("metric_snapshots") as batch:
        batch.drop_constraint("uq_metric_snapshot_key", type_="unique")
        batch.create_unique_constraint(
            "uq_metric_snapshot_key",
            [
                "account_id",
                "external_post_id",
                "metric",
                "window",
                "observed_at",
                "source",
                "definition_version",
            ],
        )
        for name in ["denominator", "numerator", "published_at", "content_kind", "platform"]:
            batch.drop_column(name)
