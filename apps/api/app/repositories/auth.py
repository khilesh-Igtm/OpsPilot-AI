from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.db.ownership import OwnerScope
from app.models import LoginSession, OAuthTransaction, User


def active_session(now: datetime, idle_cutoff: datetime) -> tuple[ColumnElement[bool], ...]:
    return (
        LoginSession.expires_at > now,
        LoginSession.last_activity_at > idle_cutoff,
        LoginSession.revoked_at.is_(None),
    )


class AuthRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def start(self, flow: OAuthTransaction) -> None:
        self.session.add(flow)

    async def consume(
        self, state_hash: str, browser_hash: str, now: datetime
    ) -> OAuthTransaction | None:
        result = await self.session.scalars(
            delete(OAuthTransaction)
            .where(
                OAuthTransaction.state_hash == state_hash,
                OAuthTransaction.browser_hash == browser_hash,
                OAuthTransaction.expires_at > now,
            )
            .returning(OAuthTransaction)
        )
        return result.one_or_none()

    async def current_user(
        self, token_hash: str, now: datetime, idle_cutoff: datetime
    ) -> tuple[User, LoginSession] | None:
        result = await self.session.execute(
            select(User, LoginSession)
            .join(LoginSession, LoginSession.user_id == User.id)
            .where(
                LoginSession.token_hash == token_hash,
                *active_session(now, idle_cutoff),
                User.is_active.is_(True),
            )
        )
        return result.tuples().one_or_none()

    async def revoke(self, token_hash: str, now: datetime) -> bool:
        result = await self.session.scalars(
            update(LoginSession)
            .where(
                LoginSession.token_hash == token_hash,
                LoginSession.revoked_at.is_(None),
            )
            .values(revoked_at=now)
            .returning(LoginSession.id)
        )
        return result.one_or_none() is not None

    def add_session(self, session: LoginSession) -> None:
        self.session.add(session)

    async def list_active(
        self, scope: OwnerScope, now: datetime, idle_cutoff: datetime
    ) -> list[LoginSession]:
        return list(
            await self.session.scalars(
                select(LoginSession)
                .where(scope.owns(LoginSession.user_id), *active_session(now, idle_cutoff))
                .order_by(LoginSession.created_at.desc(), LoginSession.id)
            )
        )

    async def lock_session(self, session_id: UUID, scope: OwnerScope) -> None:
        await self.session.scalar(
            select(LoginSession.id)
            .where(LoginSession.id == session_id, scope.owns(LoginSession.user_id))
            .with_for_update()
        )

    async def touch(
        self,
        session_id: UUID,
        scope: OwnerScope,
        now: datetime,
        idle_cutoff: datetime,
        write_cutoff: datetime,
    ) -> bool:
        active_owner = select(User.id).where(scope.owns(User.id), User.is_active.is_(True)).exists()
        result = await self.session.scalars(
            update(LoginSession)
            .where(
                LoginSession.id == session_id,
                scope.owns(LoginSession.user_id),
                LoginSession.last_activity_at <= write_cutoff,
                *active_session(now, idle_cutoff),
                active_owner,
            )
            .values(last_activity_at=now)
            .returning(LoginSession.id)
        )
        return result.one_or_none() is not None

    async def revoke_owned(
        self, scope: OwnerScope, session_id: UUID, now: datetime
    ) -> tuple[bool, bool]:
        owned = (scope.owns(LoginSession.user_id), LoginSession.id == session_id)
        updated = await self.session.scalars(
            update(LoginSession)
            .where(*owned, LoginSession.revoked_at.is_(None))
            .values(revoked_at=now)
            .returning(LoginSession.id)
        )
        if updated.one_or_none() is not None:
            return True, True
        found = await self.session.scalar(select(LoginSession.id).where(*owned))
        return found is not None, False

    async def lock_user(self, scope: OwnerScope) -> None:
        await self.session.scalar(select(User.id).where(scope.owns(User.id)).with_for_update())

    async def revoke_all(self, scope: OwnerScope, now: datetime) -> None:
        await self.session.execute(
            update(LoginSession)
            .where(scope.owns(LoginSession.user_id), LoginSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )
