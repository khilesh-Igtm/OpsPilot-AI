from asyncio import timeout
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import Database
from app.db.ownership import OwnerScope
from app.models import Approval, ApprovalAudit, User, WorkspaceGrant

REVIEW_TTL = timedelta(minutes=30)
CLAIM_TTL = timedelta(seconds=20)
AUDIT_TTL = timedelta(days=7)


class ApprovalError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def decision_event(session: AsyncSession, row: Approval, event: str, now: datetime) -> None:
    row.updated_at = now
    session.add(
        ApprovalAudit(
            id=uuid4(), approval_id=row.id, version=row.version, event=event, created_at=now
        )
    )


def terminate(
    session: AsyncSession, row: Approval, status: str, now: datetime, reason: str | None = None
) -> None:
    row.status, row.reason = status, reason
    row.claim = row.lease_until = None
    row.checkpoint = None
    if status != "uncertain":
        row.payload = None
    decision_event(session, row, status, now)


def settle(session: AsyncSession, row: Approval, now: datetime) -> None:
    if row.status == "dispatching" and row.lease_until is not None and row.lease_until <= now:
        terminate(session, row, "uncertain", now, "worker_interrupted")
    if row.status == "checking" and row.lease_until is not None and row.lease_until <= now:
        row.claim = row.lease_until = None
        row.status = "pending"
        decision_event(session, row, "check_interrupted", now)
    if row.status in {"pending", "checking"} and row.expires_at <= now:
        terminate(session, row, "expired", now)
    if row.status == "uncertain" and row.expires_at <= now:
        row.payload = None


async def redact_disconnected(session: AsyncSession, scope: OwnerScope, now: datetime) -> None:
    rows = await session.scalars(
        select(Approval)
        .where(
            scope.owns(Approval.owner_id), Approval.mode == "live", Approval.payload.is_not(None)
        )
        .order_by(Approval.id)
        .with_for_update()
    )
    for row in rows:
        if row.status in {"pending", "checking"}:
            terminate(session, row, "expired", now, "grant_changed")
        elif row.status == "dispatching":
            terminate(session, row, "uncertain", now, "grant_changed")
        row.payload = None


class ApprovalRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    @staticmethod
    async def clock(session: AsyncSession) -> datetime:
        now = await session.scalar(select(func.clock_timestamp()))
        assert isinstance(now, datetime)
        return now

    @asynccontextmanager
    async def transaction(
        self, scope: OwnerScope, *, lock_grant: bool = False, lock_owner: bool = False
    ) -> AsyncIterator[tuple[AsyncSession, WorkspaceGrant | None, datetime]]:
        async with timeout(3), self._db.sessions.begin() as session:
            if lock_owner:
                owner = await session.scalar(
                    select(User.id)
                    .where(scope.owns(User.id), User.is_active.is_(True))
                    .with_for_update()
                )
                if owner is None:
                    raise ApprovalError("not_found")
            grant = None
            if lock_grant:
                grant = await session.scalar(
                    select(WorkspaceGrant)
                    .where(scope.owns(WorkspaceGrant.owner_id))
                    .with_for_update()
                )
            yield session, grant, await self.clock(session)

    @staticmethod
    async def owned(session: AsyncSession, scope: OwnerScope, id: UUID) -> Approval:
        row = await session.scalar(
            select(Approval)
            .where(scope.owns(Approval.owner_id), Approval.id == id)
            .with_for_update()
        )
        if row is None:
            raise ApprovalError("not_found")
        return row

    async def list(self, scope: OwnerScope, *, live: bool) -> list[Approval]:
        async with self.transaction(scope, lock_grant=live) as (session, grant, now):
            rows = list(
                await session.scalars(
                    select(Approval)
                    .where(
                        scope.owns(Approval.owner_id), Approval.mode == ("live" if live else "demo")
                    )
                    .order_by(Approval.created_at.desc(), Approval.id)
                    .limit(25)
                    .with_for_update()
                )
            )
            for row in rows:
                settle(session, row, now)
                if (
                    row.mode == "live"
                    and live
                    and (
                        grant is None
                        or grant.status != "connected"
                        or grant.version != row.grant_version
                    )
                ):
                    if row.status in {"pending", "checking"}:
                        terminate(session, row, "expired", now, "grant_changed")
                    elif row.status == "dispatching":
                        terminate(session, row, "uncertain", now, "grant_changed")
                    row.payload = None
        return rows


async def clean_approvals(session: AsyncSession, now: datetime, limit: int) -> int:
    rows = list(
        await session.scalars(
            select(Approval)
            .where(Approval.payload.is_not(None), Approval.expires_at <= now)
            .order_by(Approval.expires_at, Approval.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    )
    for row in rows:
        settle(session, row, now)
    past = (
        select(Approval.id)
        .where(Approval.expires_at <= now - AUDIT_TTL)
        .order_by(Approval.expires_at, Approval.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    deleted = await session.scalars(
        delete(Approval).where(Approval.id.in_(past)).returning(Approval.id)
    )
    return len(rows) + len(deleted.all())
