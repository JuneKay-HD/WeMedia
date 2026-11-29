"""Content asset revisions and provenance.

Revision ID: 0008_asset_revisions
Revises: 0007_knowledge_workspaces
Create Date: 2026-11-05
"""

import sqlalchemy as sa
from alembic import op

revision = "0008_asset_revisions"
down_revision = "0007_knowledge_workspaces"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    columns = _columns("content_assets")
    additions = (
        ("revision", sa.Integer(), "1"),
        ("producer_execution_id", sa.String(36), None),
        ("content_revision_id", sa.String(36), None),
        ("lifecycle", sa.String(20), "'active'"),
        ("reviewed_hash", sa.String(64), None),
    )
    for name, column_type, server_default in additions:
        if name not in columns:
            op.add_column(
                "content_assets",
                sa.Column(
                    name,
                    column_type,
                    nullable=True if server_default is None else False,
                    server_default=server_default,
                ),
            )


def downgrade() -> None:
    columns = _columns("content_assets")
    for name in (
        "reviewed_hash",
        "lifecycle",
        "content_revision_id",
        "producer_execution_id",
        "revision",
    ):
        if name in columns:
            op.drop_column("content_assets", name)
