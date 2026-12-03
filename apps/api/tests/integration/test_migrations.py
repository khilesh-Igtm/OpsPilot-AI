from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, create_engine, inspect, text
from sqlalchemy.pool import NullPool

from app.core.settings import Settings

pytestmark = pytest.mark.postgres


def users_revision(connection: Connection) -> str | None:
    if not inspect(connection).has_table("alembic_version"):
        return None
    return connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()


def test_upgrade_downgrade_reupgrade_and_drift(
    postgres_settings: Settings, migration_config: Config
) -> None:
    url = postgres_settings.postgres_url()
    assert url is not None
    engine = create_engine(
        url, poolclass=NullPool, connect_args={"connect_timeout": 3}, hide_parameters=True
    )
    try:
        command.downgrade(migration_config, "base")
        with engine.connect() as connection:
            assert not inspect(connection).has_table("users")
            assert users_revision(connection) is None

        command.upgrade(migration_config, "head")
        with engine.connect() as connection:
            inspector = inspect(connection)
            assert inspector.get_pk_constraint("users")["name"] == "pk_users"
            assert [
                constraint["name"] for constraint in inspector.get_unique_constraints("users")
            ] == ["uq_users_google_sub"]
            assert {
                constraint["name"] for constraint in inspector.get_check_constraints("users")
            } == {
                "ck_users_google_sub_nonblank",
                "ck_users_email_nonblank",
            }
            assert inspector.has_table("sessions")
            assert inspector.has_table("oauth_transactions")
            assert inspector.get_columns("sessions")[-1]["name"] == "last_activity_at"
            assert users_revision(connection) == "0003_session_activity"
        command.check(migration_config)

        command.downgrade(migration_config, "0002_auth_sessions")
        with engine.begin() as connection:
            assert "last_activity_at" not in {
                column["name"] for column in inspect(connection).get_columns("sessions")
            }
            ids = {"user_id": uuid4(), "session_id": uuid4()}
            connection.execute(
                text(
                    "INSERT INTO users (id, google_sub, email) "
                    "VALUES (:user_id, 'migration-test', 'migration@example.test')"
                ),
                ids,
            )
            connection.execute(
                text(
                    "INSERT INTO sessions (id, user_id, token_hash, created_at, expires_at) "
                    "VALUES (:session_id, :user_id, 'synthetic', now(), now() + interval '7 days')"
                ),
                ids,
            )
        command.upgrade(migration_config, "head")
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT last_activity_at = created_at FROM sessions")
                ).scalar_one()
                is True
            )
        command.downgrade(migration_config, "0002_auth_sessions")
        with engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM sessions")).scalar_one() == 1

        command.downgrade(migration_config, "0001_create_users")
        with engine.connect() as connection:
            inspector = inspect(connection)
            assert inspector.has_table("users")
            assert not inspector.has_table("sessions")
            assert not inspector.has_table("oauth_transactions")

        command.downgrade(migration_config, "base")
        with engine.connect() as connection:
            assert not inspect(connection).has_table("users")
            assert users_revision(connection) is None

        command.upgrade(migration_config, "head")
        with engine.connect() as connection:
            assert inspect(connection).has_table("users")
            assert users_revision(connection) == "0003_session_activity"
        command.check(migration_config)
    finally:
        engine.dispose()
