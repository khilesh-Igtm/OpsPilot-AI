from asyncio import timeout
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import Database
from app.db.ownership import OwnerScope
from app.models import WorkspaceConsent, WorkspaceGrant


class WorkspaceRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def read(self, scope: OwnerScope) -> WorkspaceGrant | None:
        async with timeout(5), self._database.sessions() as session:
            rows = await session.scalars(
                select(WorkspaceGrant).where(scope.owns(WorkspaceGrant.owner_id))
            )
            return rows.one_or_none()

    @asynccontextmanager
    async def locked(
        self,
        scope: OwnerScope,
        *,
        create: bool = False,
    ) -> AsyncIterator[tuple[AsyncSession, WorkspaceGrant | None, datetime]]:
        async with timeout(5), self._database.sessions.begin() as session:
            if create:
                await session.execute(
                    insert(WorkspaceGrant)
                    .values(
                        owner_id=scope.user_id,
                        version=0,
                        status="disconnected",
                        gmail=False,
                        calendar=False,
                    )
                    .on_conflict_do_nothing(index_elements=[WorkspaceGrant.owner_id])
                )
            grant = await session.scalar(
                select(WorkspaceGrant).where(scope.owns(WorkspaceGrant.owner_id)).with_for_update()
            )
            now = await session.scalar(select(func.clock_timestamp()))
            assert isinstance(now, datetime)
            yield session, grant, now

    async def consume(
        self,
        scope: OwnerScope,
        session_id: UUID,
        state_hash: str,
    ) -> WorkspaceConsent | None:
        async with timeout(5), self._database.sessions.begin() as session:
            return await session.scalar(
                delete(WorkspaceConsent)
                .where(
                    scope.owns(WorkspaceConsent.owner_id),
                    WorkspaceConsent.session_id == session_id,
                    WorkspaceConsent.state_hash == state_hash,
                    WorkspaceConsent.expires_at > func.clock_timestamp(),
                )
                .returning(WorkspaceConsent)
            )


async def delete_expired_consents(session: AsyncSession, now: datetime, limit: int) -> int:
    batch = (
        select(WorkspaceConsent.owner_id)
        .where(WorkspaceConsent.expires_at <= now)
        .order_by(WorkspaceConsent.expires_at, WorkspaceConsent.owner_id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    deleted = await session.scalars(
        delete(WorkspaceConsent)
        .where(WorkspaceConsent.owner_id.in_(batch))
        .returning(WorkspaceConsent.owner_id)
    )
    return len(deleted.all())
