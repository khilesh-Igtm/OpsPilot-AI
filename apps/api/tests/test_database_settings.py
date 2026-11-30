from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.settings import Settings


@pytest.fixture(autouse=True)
def isolate_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    for key in (
        "DATABASE_URL",
        "DB_POOL_SIZE",
        "DB_MAX_OVERFLOW",
        "DB_POOL_TIMEOUT_SECONDS",
        "DB_POOL_PRE_PING",
        "DB_CONNECT_TIMEOUT_SECONDS",
        "DB_READINESS_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(f"OPSPILOT_{key}", raising=False)


def test_database_defaults() -> None:
    settings = Settings()
    assert settings.postgres_url() is None
    assert settings.db_pool_size == 5
    assert settings.db_max_overflow == 5
    assert settings.db_pool_timeout_seconds == 10
    assert settings.db_pool_pre_ping is True
    assert settings.db_connect_timeout_seconds == 3
    assert settings.db_readiness_timeout_seconds == 2


def test_database_url_and_pool_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "OPSPILOT_DATABASE_URL", "postgresql+psycopg://tester:synthetic%40secret@db/opspilot"
    )
    monkeypatch.setenv("OPSPILOT_DB_POOL_SIZE", "2")
    monkeypatch.setenv("OPSPILOT_DB_MAX_OVERFLOW", "0")
    monkeypatch.setenv("OPSPILOT_DB_POOL_PRE_PING", "false")

    settings = Settings()
    url = settings.postgres_url()
    assert url is not None
    assert (url.host, url.username, url.database) == ("db", "tester", "opspilot")
    assert url.password == "synthetic@secret"
    assert url.password not in repr(settings)
    assert settings.db_pool_size == 2
    assert settings.db_max_overflow == 0
    assert not settings.db_pool_pre_ping


def test_empty_database_url_disables_connectivity(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPSPILOT_DATABASE_URL", "")
    assert Settings().postgres_url() is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("DATABASE_URL", "sqlite:///synthetic-secret"),
        ("DATABASE_URL", "postgresql+psycopg://tester:synthetic-secret@/opspilot"),
        ("DATABASE_URL", "postgresql+psycopg://tester:synthetic-secret@db:invalid/opspilot"),
        ("DATABASE_URL", "postgresql+psycopg://tester:synthetic-secret@db:65536/opspilot"),
        ("DATABASE_URL", "postgresql+psycopg://tester:synthetic-secret@db/opspilot?host=other"),
        ("DB_POOL_SIZE", "0"),
        ("DB_MAX_OVERFLOW", "-1"),
        ("DB_POOL_TIMEOUT_SECONDS", "0"),
        ("DB_POOL_PRE_PING", "unknown"),
        ("DB_CONNECT_TIMEOUT_SECONDS", "1"),
        ("DB_READINESS_TIMEOUT_SECONDS", "inf"),
    ],
)
def test_invalid_database_setting_is_redacted(
    monkeypatch: pytest.MonkeyPatch, field: str, value: str
) -> None:
    monkeypatch.setenv(f"OPSPILOT_{field}", value)
    with pytest.raises(ValidationError) as failure:
        Settings()
    assert failure.value.errors()[0]["loc"] == (field.lower(),)
    assert "synthetic-secret" not in str(failure.value)
