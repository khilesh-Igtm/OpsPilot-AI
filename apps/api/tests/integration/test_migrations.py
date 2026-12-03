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
            assert users_revision(connection) == "0002_auth_sessions"
        command.check(migration_config)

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
            assert users_revision(connection) == "0002_auth_sessions"
        command.check(migration_config)
    finally:
        engine.dispose()
