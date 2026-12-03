from datetime import datetime

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import LoginSession, OAuthTransaction, User


class AuthRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def start(self, flow: OAuthTransaction, now: datetime) -> None:
        await self.session.execute(
            delete(OAuthTransaction).where(OAuthTransaction.expires_at <= now)
        )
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

    async def current_user(self, token_hash: str, now: datetime) -> User | None:
        result = await self.session.scalars(
            select(User)
            .join(LoginSession, LoginSession.user_id == User.id)
            .where(
                LoginSession.token_hash == token_hash,
                LoginSession.expires_at > now,
                LoginSession.revoked_at.is_(None),
                User.is_active.is_(True),
            )
        )
        return result.one_or_none()

    async def revoke(self, token_hash: str, now: datetime) -> None:
        await self.session.execute(
            update(LoginSession)
            .where(
                LoginSession.token_hash == token_hash,
                LoginSession.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )

    def add_session(self, session: LoginSession) -> None:
        self.session.add(session)
