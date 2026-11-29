"""Add platform accounts, immutable content variants and publish approvals.

Revision ID: 0004_variants_approvals_accounts
Revises: 0003_content_assets
Create Date: 2026-10-29
"""

import sqlalchemy as sa
from alembic import op

revision = "0004_variants_approvals_accounts"
down_revision = "0003_content_assets"
branch_labels = None
depends_on = None


def _existing_tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    tables = _existing_tables()

    if "platform_accounts" not in tables:
        op.create_table(
            "platform_accounts",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("workspace_id", sa.String(36), nullable=False),
            sa.Column("platform", sa.String(30), nullable=False),
            sa.Column("external_account_id", sa.String(200), nullable=False),
            sa.Column("nickname", sa.String(200), nullable=False),
            sa.Column("auth_type", sa.String(30), nullable=False),
            sa.Column("encrypted_credentials", sa.String(4000), nullable=True),
            sa.Column("credentials_key_id", sa.String(20), nullable=True),
            sa.Column("scopes", sa.JSON(), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "workspace_id", "platform", "external_account_id",
                name="uq_accounts_ws_platform_ext",
            ),
        )
        op.create_index(
            "ix_platform_accounts_workspace_id", "platform_accounts", ["workspace_id"]
        )

    if "content_variants" not in tables:
        op.create_table(
            "content_variants",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("workspace_id", sa.String(36), nullable=False),
            sa.Column(
                "task_id",
                sa.String(36),
                sa.ForeignKey("content_tasks.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("platform", sa.String(30), nullable=False),
            sa.Column("content_kind", sa.String(20), nullable=False),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("payload", sa.JSON(), nullable=False),
            sa.Column("asset_ids", sa.JSON(), nullable=False),
            sa.Column("payload_hash", sa.String(64), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "task_id", "platform", "content_kind", "revision",
                name="uq_variant_revision",
            ),
        )
        op.create_index("ix_content_variants_workspace_id", "content_variants", ["workspace_id"])
        op.create_index("ix_content_variants_task_id", "content_variants", ["task_id"])

    if "publish_approvals" not in tables:
        op.create_table(
            "publish_approvals",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("workspace_id", sa.String(36), nullable=False),
            sa.Column(
                "variant_id",
                sa.String(36),
                sa.ForeignKey("content_variants.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "account_id",
                sa.String(36),
                sa.ForeignKey("platform_accounts.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("approval_hash", sa.String(64), nullable=False),
            sa.Column("visibility", sa.String(20), nullable=False),
            sa.Column("ai_disclosure", sa.Boolean(), nullable=False),
            sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("schedule_timezone", sa.String(64), nullable=True),
            sa.Column("approved_by", sa.String(36), nullable=False),
            sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("status", sa.String(20), nullable=False),
        )
        op.create_index(
            "ix_publish_approvals_workspace_id", "publish_approvals", ["workspace_id"]
        )
        op.create_index(
            "ix_publish_approvals_variant_id", "publish_approvals", ["variant_id"]
        )


def downgrade() -> None:
    tables = _existing_tables()
    for table in ("publish_approvals", "content_variants", "platform_accounts"):
        if table in tables:
            op.drop_table(table)
