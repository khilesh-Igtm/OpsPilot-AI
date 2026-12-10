"""Track incremental Calendar event-read access."""

import sqlalchemy as sa
from alembic import op

revision = "0007_calendar_events"
down_revision = "0006_gmail_readonly"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "workspace_grants",
        sa.Column("calendar_events", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.execute("DELETE FROM workspace_consents WHERE capability = 'calendar_events'")
    op.execute(
        "UPDATE workspace_grants SET status = 'reconnect', expires_at = NULL "
        "WHERE calendar_events AND status = 'connected'"
    )
    op.drop_column("workspace_grants", "calendar_events")
