from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, LargeBinary, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Approval(Base):
    __tablename__ = "workspace_approvals"
    __table_args__ = (
        UniqueConstraint("owner_id", "run_id", "service"),
        CheckConstraint(
            "status IN ('pending','rejected','expired','checking','dispatching','succeeded',"
            "'failed','uncertain')",
            name="valid_status",
        ),
        CheckConstraint("mode IN ('demo','live')", name="valid_mode"),
        CheckConstraint("service IN ('gmail','calendar')", name="valid_service"),
        CheckConstraint("version > 0", name="valid_version"),
        CheckConstraint("octet_length(payload) <= 65536", name="bounded_payload"),
        CheckConstraint("octet_length(checkpoint) <= 65536", name="bounded_checkpoint"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[UUID]
    service: Mapped[str] = mapped_column(String(8))
    kind: Mapped[str] = mapped_column(String(16))
    mode: Mapped[str] = mapped_column(String(4))
    status: Mapped[str] = mapped_column(String(12))
    reason: Mapped[str | None] = mapped_column(String(40))
    version: Mapped[int]
    grant_version: Mapped[int]
    digest: Mapped[str] = mapped_column(String(64))
    payload: Mapped[bytes | None] = mapped_column(LargeBinary)
    checkpoint: Mapped[bytes | None] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim: Mapped[UUID | None]


class ApprovalAudit(Base):
    __tablename__ = "workspace_approval_audit"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    approval_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspace_approvals.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int]
    event: Mapped[str] = mapped_column(String(24))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
