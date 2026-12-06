"""Store account-owned Workspace grants and one-time consent attempts."""

import sqlalchemy as sa
from alembic import op

revision = "0005_workspace_grants"
down_revision = "0004_workflow_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workspace_grants",
        sa.Column("owner_id", sa.Uuid, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("gmail", sa.Boolean, nullable=False),
        sa.Column("calendar", sa.Boolean, nullable=False),
        sa.Column("ciphertext", sa.LargeBinary),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("claim", sa.Uuid),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.PrimaryKeyConstraint("owner_id", name=op.f("pk_workspace_grants")),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_workspace_grants_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "status IN ('connected', 'disconnected', 'reconnect', 'revoking')",
            name=op.f("ck_workspace_grants_valid_status"),
        ),
    )
    op.create_table(
        "workspace_consents",
        sa.Column("owner_id", sa.Uuid, nullable=False),
        sa.Column("session_id", sa.Uuid, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("state_hash", sa.String(64), nullable=False),
        sa.Column("nonce", sa.String(43), nullable=False),
        sa.Column("verifier", sa.LargeBinary, nullable=False),
        sa.Column("capability", sa.String(8), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("owner_id", name=op.f("pk_workspace_consents")),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_workspace_consents_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["sessions.id"],
            name=op.f("fk_workspace_consents_session_id_sessions"),
            ondelete="CASCADE",
        ),
    )
    op.create_index(op.f("ix_workspace_consents_session_id"), "workspace_consents", ["session_id"])
    op.create_index(op.f("ix_workspace_consents_expires_at"), "workspace_consents", ["expires_at"])


def downgrade() -> None:
    op.drop_table("workspace_consents")
    op.drop_table("workspace_grants")
