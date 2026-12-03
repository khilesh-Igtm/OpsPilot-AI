from collections.abc import AsyncIterator
from os import getenv
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from app.core.settings import Settings
from app.db.database import Database, create_database

TEST_DATABASE_MARKER = "OpsPilot disposable integration database"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def postgres_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    test_url = getenv("OPSPILOT_TEST_DATABASE_URL")
    if not test_url:
        pytest.fail("Run PostgreSQL integration tests with compose.test.yaml.")

    monkeypatch.chdir(Path(__file__).resolve().parents[2])
    monkeypatch.setenv("OPSPILOT_DATABASE_URL", test_url)
    settings = Settings()
    url = settings.postgres_url()
    if (
        url is None
        or (url.host, url.port, url.database, url.username)
        != ("db-test", 5432, "opspilot_test", "opspilot_test")
        or url.query
    ):
        pytest.fail("Integration tests require the dedicated db-test service and test role.")

    engine = create_engine(
        url, poolclass=NullPool, connect_args={"connect_timeout": 3}, hide_parameters=True
    )
    try:
        with engine.connect() as connection:
            identity = connection.execute(
                text(
                    "SELECT current_database(), current_user, "
                    "shobj_description(oid, 'pg_database') "
                    "FROM pg_database WHERE datname = current_database()"
                )
            ).one()
    except SQLAlchemyError:
        pytest.fail("Could not verify the disposable PostgreSQL database.", pytrace=False)
    finally:
        engine.dispose()
    if tuple(identity) != ("opspilot_test", "opspilot_test", TEST_DATABASE_MARKER):
        pytest.fail("PostgreSQL database is missing the disposable database marker.")

    return settings


@pytest.fixture
def migration_config(postgres_settings: Settings) -> Config:
    return Config("alembic.ini")


@pytest.fixture
def migrated_database(migration_config: Config) -> None:
    command.upgrade(migration_config, "head")


@pytest.fixture
async def database(
    postgres_settings: Settings, migrated_database: None, anyio_backend: str
) -> AsyncIterator[Database]:
    database = create_database(postgres_settings)
    assert database is not None

    try:
        async with database.engine.begin() as connection:
            await connection.execute(text("DELETE FROM oauth_transactions"))
            await connection.execute(text("DELETE FROM users"))
        yield database
    finally:
        try:
            async with database.engine.begin() as connection:
                await connection.execute(text("DELETE FROM oauth_transactions"))
                await connection.execute(text("DELETE FROM users"))
        finally:
            await database.engine.dispose()
