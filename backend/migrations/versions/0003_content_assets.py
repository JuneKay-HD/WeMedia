"""Add versioned content assets.

Revision ID: 0003_content_assets
Revises: 0002_workspaces_auth
Create Date: 2026-10-29
"""

import sqlalchemy as sa
from alembic import op

revision = "0003_content_assets"
down_revision = "0002_workspaces_auth"
branch_labels = None
depends_on = None


def _existing_tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if "content_assets" in _existing_tables():
        return
    op.create_table(
        "content_assets",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("workspace_id", sa.String(36), nullable=False),
        sa.Column(
            "task_id",
            sa.String(36),
            sa.ForeignKey("content_tasks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("path", sa.String(1000), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("mime_type", sa.String(100), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("audio_present", sa.Boolean(), nullable=True),
        sa.Column("source", sa.String(30), nullable=False),
        sa.Column("license_note", sa.String(500), nullable=True),
        sa.Column("ai_metadata", sa.JSON(), nullable=False),
        sa.Column("validation", sa.JSON(), nullable=False),
        sa.Column("review_status", sa.String(20), nullable=False),
        sa.Column("is_mock", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_content_assets_workspace_id", "content_assets", ["workspace_id"])
    op.create_index("ix_content_assets_task_id", "content_assets", ["task_id"])


def downgrade() -> None:
    if "content_assets" in _existing_tables():
        op.drop_table("content_assets")
