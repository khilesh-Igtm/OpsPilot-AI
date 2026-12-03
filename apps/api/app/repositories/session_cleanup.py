from datetime import datetime, timedelta

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import LoginSession, OAuthTransaction


async def delete_stale_sessions(
    session: AsyncSession, cutoff: datetime, idle_timeout: timedelta, limit: int
) -> int:
    candidates = (
        select(LoginSession.id)
        .where(
            or_(
                LoginSession.expires_at <= cutoff,
                LoginSession.last_activity_at <= cutoff - idle_timeout,
                LoginSession.revoked_at <= cutoff,
            )
        )
        .order_by(LoginSession.expires_at, LoginSession.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    deleted = await session.scalars(
        delete(LoginSession).where(LoginSession.id.in_(candidates)).returning(LoginSession.id)
    )
    return len(deleted.all())


async def delete_abandoned_flows(session: AsyncSession, now: datetime, limit: int) -> int:
    candidates = (
        select(OAuthTransaction.state_hash)
        .where(OAuthTransaction.expires_at <= now)
        .order_by(OAuthTransaction.expires_at, OAuthTransaction.state_hash)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    deleted = await session.scalars(
        delete(OAuthTransaction)
        .where(OAuthTransaction.state_hash.in_(candidates))
        .returning(OAuthTransaction.state_hash)
    )
    return len(deleted.all())
