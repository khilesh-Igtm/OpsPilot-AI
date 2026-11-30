import asyncio
from uuid import uuid4

import pytest
from psycopg.errors import UniqueViolation
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db.database import Database
from app.repositories.users import UserProfile, UserRepository

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]
PROFILE = UserProfile("test-user@example.test", True, "Test User")


async def test_create_and_lookup_in_new_session(database: Database) -> None:
    async with database.sessions.begin() as session:
        created = await UserRepository(session).create(google_sub="synthetic-1", profile=PROFILE)
        assert created.id.version == 4
        assert created.email_verified
        assert created.is_active
        assert created.avatar_url is None
        assert created.created_at.utcoffset() is not None
        assert created.updated_at == created.created_at

    async with database.sessions() as session:
        repository = UserRepository(session)
        assert (await repository.get_by_id(created.id)) is not None
        found = await repository.get_by_google_sub("synthetic-1")
        assert found is not None
        assert found.id == created.id
        assert found.email == PROFILE.email


async def test_missing_lookup_and_update(database: Database) -> None:
    async with database.sessions() as session:
        repository = UserRepository(session)
        missing_id = uuid4()
        assert await repository.get_by_id(missing_id) is None
        assert await repository.get_by_google_sub("missing") is None
        assert await repository.update_profile(missing_id, PROFILE) is None


async def test_profile_update_persists_and_preserves_identity(database: Database) -> None:
    async with database.sessions.begin() as session:
        created = await UserRepository(session).create(google_sub="profile-test", profile=PROFILE)

    changed = UserProfile("revised@example.test", False, None, "https://example.test/avatar")
    async with database.sessions.begin() as session:
        updated = await UserRepository(session).update_profile(created.id, changed)
        assert updated is not None
        assert updated.updated_at > created.updated_at
        assert updated.created_at == created.created_at

    async with database.sessions() as session:
        found = await UserRepository(session).get_by_id(created.id)
        assert found is not None
        assert found.google_sub == "profile-test"
        assert found.is_active
        assert (found.email, found.email_verified, found.display_name, found.avatar_url) == (
            changed.email,
            changed.email_verified,
            changed.display_name,
            changed.avatar_url,
        )


async def test_duplicate_subject_rejected_but_email_can_repeat(database: Database) -> None:
    async with database.sessions.begin() as session:
        repository = UserRepository(session)
        await repository.create(google_sub="distinct-A", profile=PROFILE)
        await repository.create(google_sub="distinct-B", profile=PROFILE)

    with pytest.raises(IntegrityError) as failure:
        async with database.sessions.begin() as session:
            await UserRepository(session).create(google_sub="distinct-A", profile=PROFILE)

    error = failure.value.orig
    assert isinstance(error, UniqueViolation)
    assert error.diag.constraint_name == "uq_users_google_sub"


async def test_database_defaults_and_direct_sql_timestamp_policy(database: Database) -> None:
    user_id = uuid4()
    async with database.engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO users (id, google_sub, email) VALUES (:id, :sub, :email)"),
            {"id": user_id, "sub": "raw-sql", "email": "original@example.test"},
        )

    async with database.sessions() as session:
        original = await UserRepository(session).get_by_id(user_id)
        assert original is not None
        assert not original.email_verified
        assert original.is_active
        assert original.created_at == original.updated_at

    async with database.engine.begin() as connection:
        await connection.execute(
            text("UPDATE users SET email = :email WHERE id = :id"),
            {"id": user_id, "email": "updated@example.test"},
        )

    async with database.sessions() as session:
        updated = await UserRepository(session).get_by_id(user_id)
        assert updated is not None
        assert updated.email == "updated@example.test"
        assert updated.updated_at == original.updated_at


async def test_concurrent_duplicate_subject_has_one_winner(database: Database) -> None:
    barrier = asyncio.Barrier(2)

    async def insert() -> str:
        try:
            async with database.sessions.begin() as session:
                await session.connection()
                await barrier.wait()
                await UserRepository(session).create(google_sub="concurrent-sub", profile=PROFILE)
            return "committed"
        except IntegrityError as error:
            assert isinstance(error.orig, UniqueViolation)
            assert error.orig.diag.constraint_name == "uq_users_google_sub"
            return "duplicate"

    async with asyncio.timeout(15):
        outcomes = await asyncio.gather(insert(), insert())

    assert sorted(outcomes) == ["committed", "duplicate"]
    async with database.sessions() as session:
        assert await UserRepository(session).get_by_google_sub("concurrent-sub") is not None


async def test_explicit_unit_of_work_rolls_back_on_exception(database: Database) -> None:
    with pytest.raises(RuntimeError, match="synthetic rollback"):
        async with database.sessions.begin() as session:
            await UserRepository(session).create(google_sub="rollback-test", profile=PROFILE)
            raise RuntimeError("synthetic rollback")

    async with database.sessions() as session:
        assert await UserRepository(session).get_by_google_sub("rollback-test") is None
