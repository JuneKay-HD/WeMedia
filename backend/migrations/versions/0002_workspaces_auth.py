"""Add single-workspace identity, sessions and task ownership.

Existing tasks are assigned to a deterministic default workspace. The first
owner account is created via ``python -m app.cli.create_owner`` after the
migration, so no credentials are embedded in migration code.

Revision ID: 0002_workspaces_auth
Revises: 0001_legacy_baseline
Create Date: 2026-10-29
"""

import sqlalchemy as sa
from alembic import op

revision = "0002_workspaces_auth"
down_revision = "0001_legacy_baseline"
branch_labels = None
depends_on = None

DEFAULT_WORKSPACE_ID = "00000000-0000-0000-0000-000000000001"
_NOW = "2026-10-29 00:00:00+00:00"


def _existing_tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _existing_columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    tables = _existing_tables()

    if "users" not in tables:
        op.create_table(
            "users",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("email", sa.String(320), nullable=False),
            sa.Column("display_name", sa.String(100), nullable=False),
            sa.Column("password_hash", sa.String(500), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("email", name="uq_users_email"),
        )

    if "workspaces" not in tables:
        op.create_table(
            "workspaces",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("name", sa.String(200), nullable=False),
            sa.Column("timezone", sa.String(64), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )

    if "memberships" not in tables:
        op.create_table(
            "memberships",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column(
                "workspace_id",
                sa.String(36),
                sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "user_id",
                sa.String(36),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("role", sa.String(20), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("workspace_id", "user_id", name="uq_memberships_workspace_user"),
        )
        op.create_index("ix_memberships_workspace_id", "memberships", ["workspace_id"])
        op.create_index("ix_memberships_user_id", "memberships", ["user_id"])

    if "auth_sessions" not in tables:
        op.create_table(
            "auth_sessions",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column(
                "user_id",
                sa.String(36),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("token_hash", sa.String(64), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("token_hash", name="uq_auth_sessions_token_hash"),
        )
        op.create_index("ix_auth_sessions_user_id", "auth_sessions", ["user_id"])

    if "workspace_id" not in _existing_columns("content_tasks"):
        op.add_column("content_tasks", sa.Column("workspace_id", sa.String(36), nullable=True))
        op.create_index("ix_content_tasks_workspace_id", "content_tasks", ["workspace_id"])

    bind = op.get_bind()
    workspace_exists = bind.execute(
        sa.text("SELECT 1 FROM workspaces WHERE id = :id"), {"id": DEFAULT_WORKSPACE_ID}
    ).first()
    if workspace_exists is None:
        bind.execute(
            sa.text(
                "INSERT INTO workspaces (id, name, timezone, created_at) "
                "VALUES (:id, :name, :timezone, :created_at)"
            ),
            {
                "id": DEFAULT_WORKSPACE_ID,
                "name": "默认工作区",
                "timezone": "Asia/Shanghai",
                "created_at": _NOW,
            },
        )
    bind.execute(
        sa.text("UPDATE content_tasks SET workspace_id = :ws WHERE workspace_id IS NULL"),
        {"ws": DEFAULT_WORKSPACE_ID},
    )


def downgrade() -> None:
    if "workspace_id" in _existing_columns("content_tasks"):
        op.drop_index("ix_content_tasks_workspace_id", table_name="content_tasks")
        op.drop_column("content_tasks", "workspace_id")
    for table in ("auth_sessions", "memberships", "workspaces", "users"):
        if table in _existing_tables():
            op.drop_table(table)
