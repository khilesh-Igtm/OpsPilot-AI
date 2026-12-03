from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.core.settings import CALLBACK_PATH, Settings
from app.main import app


@pytest.fixture(autouse=True)
def isolate_auth_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    for name in (
        "GOOGLE_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
        "GOOGLE_REDIRECT_URI",
        "FRONTEND_URL",
        "AUTH_LOCAL_DEVELOPMENT",
        "SESSION_COOKIE_SECURE",
        "DATABASE_URL",
    ):
        monkeypatch.delenv("OPSPILOT_" + name, raising=False)


@pytest.mark.parametrize(
    "origin", ["https://evil.test/path", "https://user@evil.test", "//evil.test"]
)
def test_invalid_origin(origin: str) -> None:
    with pytest.raises(ValidationError):
        Settings(frontend_url=origin)


def test_insecure_cookies_require_explicit_loopback() -> None:
    with pytest.raises(ValidationError):
        Settings(session_cookie_secure=False)
    with pytest.raises(ValidationError):
        Settings(
            frontend_url="http://app.example.test",
            session_cookie_secure=False,
            auth_local_development=True,
        )
    assert not Settings(
        auth_local_development=True, session_cookie_secure=False
    ).session_cookie_secure


def test_callback_and_credentials_are_validated_without_secret_in_errors() -> None:
    with pytest.raises(ValidationError) as error:
        Settings(
            google_client_id="test",
            google_client_secret=SecretStr("synthetic-private-secret"),
            google_redirect_uri="https://example.test" + CALLBACK_PATH,
        )
    assert "synthetic-private-secret" not in str(error.value)


def test_unconfigured_login_and_unauthenticated_me() -> None:
    with TestClient(app, follow_redirects=False) as client:
        response = client.get("/api/auth/google/login")
        assert response.status_code == 303
        assert response.headers["location"] == "http://127.0.0.1:3000/?auth=unavailable"
        assert response.headers["cache-control"] == "no-store"
        response = client.get("/api/auth/me")
        assert response.status_code == 401
        assert response.headers["cache-control"] == "no-store"


def test_session_defaults_and_invalid_policy_combinations() -> None:
    settings = Settings()
    assert settings.session_ttl_seconds == 604800
    assert settings.session_idle_timeout_seconds == 86400
    assert settings.session_activity_interval_seconds == 300
    assert settings.session_retention_seconds == 2592000
    with pytest.raises(ValidationError):
        Settings(session_ttl_seconds=3600)
    with pytest.raises(ValidationError):
        Settings(session_idle_timeout_seconds=300, session_activity_interval_seconds=300)
    with pytest.raises(ValidationError):
        Settings(session_retention_seconds=-1)
