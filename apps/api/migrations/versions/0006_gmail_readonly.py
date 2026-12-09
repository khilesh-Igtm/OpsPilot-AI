"""Track incremental Gmail read access separately from metadata."""

import sqlalchemy as sa
from alembic import op

revision = "0006_gmail_readonly"
down_revision = "0005_workspace_grants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "workspace_grants",
        sa.Column("gmail_readonly", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.alter_column("workspace_consents", "capability", type_=sa.String(16))


def downgrade() -> None:
    # Cancel pending requests Phase 3.1 cannot interpret. Keep all existing grants.
    op.execute("DELETE FROM workspace_consents WHERE capability = 'gmail_readonly'")
    op.execute(
        "UPDATE workspace_grants SET status = 'reconnect', expires_at = NULL "
        "WHERE gmail_readonly AND status = 'connected'"
    )
    op.alter_column("workspace_consents", "capability", type_=sa.String(8))
    op.drop_column("workspace_grants", "gmail_readonly")
