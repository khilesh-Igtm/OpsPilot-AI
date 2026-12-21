from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, LargeBinary, String, false
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class WorkspaceGrant(Base):
    __tablename__ = "workspace_grants"
    __table_args__ = (
        CheckConstraint(
            "status IN ('connected', 'disconnected', 'reconnect', 'revoking')",
            name="valid_status",
        ),
    )

    owner_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int]
    status: Mapped[str] = mapped_column(String(16))
    gmail: Mapped[bool]
    gmail_readonly: Mapped[bool] = mapped_column(server_default=false())
    calendar: Mapped[bool]
    calendar_events: Mapped[bool] = mapped_column(server_default=false())
    gmail_send: Mapped[bool] = mapped_column(server_default=false())
    calendar_write: Mapped[bool] = mapped_column(server_default=false())
    ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim: Mapped[UUID | None]
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WorkspaceConsent(Base):
    __tablename__ = "workspace_consents"

    owner_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    session_id: Mapped[UUID] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int]
    state_hash: Mapped[str] = mapped_column(String(64))
    nonce: Mapped[str] = mapped_column(String(43))
    verifier: Mapped[bytes] = mapped_column(LargeBinary)
    capability: Mapped[str] = mapped_column(String(16))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
