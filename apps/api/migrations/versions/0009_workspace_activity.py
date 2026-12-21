"""Retain bounded metadata for Workspace read execution history."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0009_workspace_activity"
down_revision = "0008_workspace_approvals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workspace_activity",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("workflow", sa.String(32), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("failure", sa.String(40)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("tools", JSONB(), nullable=False),
    )
    op.create_index("ix_workspace_activity_created_at", "workspace_activity", ["created_at"])
    op.create_index(
        "ix_workspace_activity_owner_created", "workspace_activity", ["owner_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_table("workspace_activity")
