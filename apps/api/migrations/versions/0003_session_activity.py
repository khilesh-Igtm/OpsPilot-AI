"""Record session activity without granting extra time to existing sessions."""

import sqlalchemy as sa
from alembic import op

revision = "0003_session_activity"
down_revision = "0002_auth_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sessions", sa.Column("last_activity_at", sa.DateTime(timezone=True)))
    op.execute("UPDATE sessions SET last_activity_at = created_at")
    op.alter_column("sessions", "last_activity_at", nullable=False)
    op.create_check_constraint(
        op.f("ck_sessions_activity_within_lifetime"),
        "sessions",
        "last_activity_at >= created_at AND last_activity_at < expires_at",
    )
    op.create_index(op.f("ix_sessions_last_activity_at"), "sessions", ["last_activity_at"])


def downgrade() -> None:
    op.drop_index(op.f("ix_sessions_last_activity_at"), table_name="sessions")
    op.drop_constraint(op.f("ck_sessions_activity_within_lifetime"), "sessions", type_="check")
    op.drop_column("sessions", "last_activity_at")
