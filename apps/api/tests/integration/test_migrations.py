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
            assert {index["name"] for index in inspector.get_indexes("sessions")} >= {
                "ix_sessions_expires_at",
                "ix_sessions_user_id",
                "ix_sessions_last_activity_at",
            }
            assert "ix_oauth_transactions_expires_at" in {
                index["name"] for index in inspector.get_indexes("oauth_transactions")
            }
            assert {
                constraint["name"] for constraint in inspector.get_check_constraints("sessions")
            } == {"ck_sessions_expiry_after_creation", "ck_sessions_activity_within_lifetime"}
            assert [
                constraint["column_names"]
                for constraint in inspector.get_unique_constraints("sessions")
            ] == [["token_hash"]]
            (owner_fk,) = inspector.get_foreign_keys("sessions")
            assert owner_fk["constrained_columns"] == ["user_id"]
            assert owner_fk["referred_table"] == "users"
            assert owner_fk.get("options", {}).get("ondelete") == "CASCADE"
            assert inspector.has_table("workflow_runs")
            assert inspector.has_table("workspace_grants")
            assert inspector.has_table("workspace_consents")
            assert users_revision(connection) == "0008_workspace_approvals"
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
            original = connection.execute(
                text("SELECT id, user_id, token_hash, created_at, expires_at FROM sessions")
            ).one()
        command.upgrade(migration_config, "head")
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT id, user_id, token_hash, created_at, expires_at FROM sessions")
                ).one()
                == original
            )
            assert (
                connection.execute(
                    text("SELECT last_activity_at = created_at FROM sessions")
                ).scalar_one()
                is True
            )
        command.downgrade(migration_config, "0005_workspace_grants")
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO workspace_grants "
                    "(owner_id, version, status, gmail, calendar, ciphertext) "
                    "VALUES (:user_id, 1, 'connected', true, true, :cipher)"
                ),
                {"user_id": ids["user_id"], "cipher": b"migration-fixture"},
            )
        command.upgrade(migration_config, "head")
        with engine.connect() as connection:
            assert tuple(
                connection.execute(
                    text(
                        "SELECT status, gmail, calendar, gmail_readonly, calendar_events, "
                        "ciphertext FROM workspace_grants"
                    )
                ).one()
            ) == ("connected", True, True, False, False, b"migration-fixture")
        command.check(migration_config)
        command.downgrade(migration_config, "0002_auth_sessions")
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT id, user_id, token_hash, created_at, expires_at FROM sessions")
                ).one()
                == original
            )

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
            assert users_revision(connection) == "0008_workspace_approvals"
        command.check(migration_config)
    finally:
        engine.dispose()
