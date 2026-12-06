"""Store bounded encrypted workflow checkpoints and execution claims."""

import sqlalchemy as sa
from alembic import op

revision = "0004_workflow_runs"
down_revision = "0003_session_activity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workflow_runs",
        sa.Column("id", sa.Uuid, nullable=False),
        sa.Column("thread_id", sa.Uuid, nullable=False),
        sa.Column("owner_id", sa.Uuid, nullable=False),
        sa.Column("mode", sa.String(8), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("state_version", sa.Integer, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deadline_at", sa.DateTime(timezone=True)),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("claim_token", sa.Uuid),
        sa.Column("in_node", sa.Boolean, nullable=False),
        sa.Column("checkpoint_id", sa.String(36)),
        sa.Column("payload", sa.LargeBinary, nullable=False),
        sa.Column("failure", sa.String(32)),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_runs")),
        sa.UniqueConstraint("thread_id", name=op.f("uq_workflow_runs_thread_id")),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_workflow_runs_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("mode IN ('demo', 'live')", name=op.f("ck_workflow_runs_valid_mode")),
        sa.CheckConstraint(
            "status IN ('ready', 'running', 'done', 'failed', 'uncertain')",
            name=op.f("ck_workflow_runs_valid_status"),
        ),
        sa.CheckConstraint(
            "octet_length(payload) <= 524288", name=op.f("ck_workflow_runs_bounded_payload")
        ),
    )
    op.create_index(op.f("ix_workflow_runs_owner_id"), "workflow_runs", ["owner_id"])
    op.create_index(op.f("ix_workflow_runs_expires_at"), "workflow_runs", ["expires_at"])


def downgrade() -> None:
    op.drop_table("workflow_runs")
