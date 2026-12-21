"""Store scoped Workspace write approvals and sanitized decision evidence."""

import sqlalchemy as sa
from alembic import op

revision = "0008_workspace_approvals"
down_revision = "0007_calendar_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for scope in ("gmail_send", "calendar_write"):
        op.add_column(
            "workspace_grants",
            sa.Column(scope, sa.Boolean, nullable=False, server_default=sa.false()),
        )
    op.create_table(
        "workspace_approvals",
        sa.Column("id", sa.Uuid, nullable=False),
        sa.Column("owner_id", sa.Uuid, nullable=False),
        sa.Column("run_id", sa.Uuid, nullable=False),
        sa.Column("service", sa.String(8), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("mode", sa.String(4), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("reason", sa.String(40)),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("grant_version", sa.Integer, nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("payload", sa.LargeBinary),
        sa.Column("checkpoint", sa.LargeBinary),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("claim", sa.Uuid),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspace_approvals")),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            ondelete="CASCADE",
            name=op.f("fk_workspace_approvals_owner_id_users"),
        ),
        sa.UniqueConstraint(
            "owner_id",
            "run_id",
            "service",
            name=op.f("uq_workspace_approvals_owner_id_run_id_service"),
        ),
        sa.CheckConstraint(
            "status IN ('pending','rejected','expired','checking','dispatching','succeeded',"
            "'failed','uncertain')",
            name=op.f("ck_workspace_approvals_valid_status"),
        ),
        sa.CheckConstraint(
            "mode IN ('demo','live')", name=op.f("ck_workspace_approvals_valid_mode")
        ),
        sa.CheckConstraint(
            "service IN ('gmail','calendar')", name=op.f("ck_workspace_approvals_valid_service")
        ),
        sa.CheckConstraint("version > 0", name=op.f("ck_workspace_approvals_valid_version")),
        sa.CheckConstraint(
            "octet_length(payload) <= 65536", name=op.f("ck_workspace_approvals_bounded_payload")
        ),
        sa.CheckConstraint(
            "octet_length(checkpoint) <= 65536",
            name=op.f("ck_workspace_approvals_bounded_checkpoint"),
        ),
    )
    for column in ("owner_id", "expires_at"):
        op.create_index(op.f(f"ix_workspace_approvals_{column}"), "workspace_approvals", [column])
    op.create_table(
        "workspace_approval_audit",
        sa.Column("id", sa.Uuid, nullable=False),
        sa.Column("approval_id", sa.Uuid, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("event", sa.String(24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspace_approval_audit")),
        sa.ForeignKeyConstraint(
            ["approval_id"],
            ["workspace_approvals.id"],
            ondelete="CASCADE",
            name=op.f("fk_workspace_approval_audit_approval_id_workspace_approvals"),
        ),
    )
    op.create_index(
        op.f("ix_workspace_approval_audit_approval_id"), "workspace_approval_audit", ["approval_id"]
    )


def downgrade() -> None:
    op.drop_table("workspace_approval_audit")
    op.drop_table("workspace_approvals")
    op.execute(
        "DELETE FROM workspace_consents WHERE capability IN ('gmail_send', 'calendar_write')"
    )
    op.execute(
        "UPDATE workspace_grants SET status = 'reconnect', expires_at = NULL "
        "WHERE (gmail_send OR calendar_write) AND status = 'connected'"
    )
    for scope in ("calendar_write", "gmail_send"):
        op.drop_column("workspace_grants", scope)
