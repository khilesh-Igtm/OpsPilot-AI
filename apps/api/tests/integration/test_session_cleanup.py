from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.settings import Settings
from app.db.database import Database
from app.maintenance import cleanup
from app.models import LoginSession, OAuthTransaction
from app.repositories.users import UserProfile, UserRepository
from app.services.auth import token_hash

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]


async def test_cleanup_bounded_retained_and_idempotent(
    database: Database, postgres_settings: Settings
) -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    day = timedelta(days=1)
    examples = {
        "absolute": (now - 40 * day, now - 31 * day, None),
        "idle": (now - 32 * day, now + day, None),
        "revoked": (now - 35 * day, now + day, now - 31 * day),
        "recent-revocation": (now - day, now + day, now - day),
        "recent-expiry": (now - 2 * day, now - day, None),
        "active": (now - day / 2, now + day, None),
    }
    async with database.sessions.begin() as session:
        owner = await UserRepository(session).create(
            google_sub="synthetic-cleanup", profile=UserProfile("cleanup@example.test", True)
        )
        for name, (activity, expires, revoked) in examples.items():
            session.add(
                LoginSession(
                    user_id=owner.id,
                    token_hash=token_hash(name),
                    created_at=activity,
                    last_activity_at=activity,
                    expires_at=expires,
                    revoked_at=revoked,
                )
            )
        for name, expires_at in [("expired-flow", now), ("active-flow", now + day)]:
            session.add(
                OAuthTransaction(
                    state_hash=token_hash(name),
                    browser_hash=token_hash("synthetic-browser"),
                    nonce="synthetic-nonce",
                    verifier="synthetic-verifier",
                    expires_at=expires_at,
                )
            )

    assert await cleanup(database, postgres_settings, now=now, batch_size=1) == (1, 1)
    assert await cleanup(database, postgres_settings, now=now, batch_size=1) == (1, 0)
    assert await cleanup(database, postgres_settings, now=now, batch_size=1) == (1, 0)
    assert await cleanup(database, postgres_settings, now=now, batch_size=1) == (0, 0)
    async with database.sessions() as session:
        assert set(await session.scalars(select(LoginSession.token_hash))) == {
            token_hash(name) for name in ["recent-revocation", "recent-expiry", "active"]
        }
        assert list(await session.scalars(select(OAuthTransaction.state_hash))) == [
            token_hash("active-flow")
        ]
