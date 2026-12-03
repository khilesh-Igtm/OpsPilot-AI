from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

CALLBACK_PATH = "/api/auth/google/callback"


def parse_postgres_url(value: SecretStr) -> URL:
    try:
        url = make_url(value.get_secret_value())
    except (ArgumentError, ValueError):
        raise ValueError(
            "Expected a postgresql+psycopg URL with a host, user and database"
        ) from None
    if url.drivername != "postgresql+psycopg" or not (url.host and url.username and url.database):
        raise ValueError("Expected a postgresql+psycopg URL with a host, user and database")
    if url.port is not None and not 1 <= url.port <= 65535:
        raise ValueError("Expected a PostgreSQL port between 1 and 65535")
    if url.query.keys() - {"sslmode", "sslrootcert"}:
        raise ValueError("Only sslmode and sslrootcert URL options are supported")
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="OPSPILOT_",
        env_file=".env",
        env_file_encoding="utf-8",
        hide_input_in_errors=True,
    )

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    database_url: SecretStr | None = None
    db_pool_size: int = Field(default=5, ge=1)
    db_max_overflow: int = Field(default=5, ge=0)
    db_pool_timeout_seconds: float = Field(default=10, gt=0, allow_inf_nan=False)
    db_pool_pre_ping: bool = True
    db_connect_timeout_seconds: int = Field(default=3, ge=2)
    db_readiness_timeout_seconds: float = Field(default=2, gt=0, allow_inf_nan=False)
    google_client_id: str = ""
    google_client_secret: SecretStr = SecretStr("")
    google_redirect_uri: str = ""
    frontend_url: str = "http://127.0.0.1:3000"
    session_ttl_seconds: int = Field(default=604800, ge=60, le=2592000)
    session_idle_timeout_seconds: int = Field(default=86400, ge=2, le=2592000)
    session_activity_interval_seconds: int = Field(default=300, ge=1, le=86400)
    session_retention_seconds: int = Field(default=2592000, ge=0, le=31536000)
    session_cookie_secure: bool = True
    auth_local_development: bool = False

    @model_validator(mode="after")
    def validate_auth(self) -> "Settings":
        if not (
            self.session_activity_interval_seconds
            < self.session_idle_timeout_seconds
            <= self.session_ttl_seconds
        ):
            raise ValueError(
                "Session activity interval must be below idle timeout, at or below TTL"
            )
        origin = urlsplit(self.frontend_url)
        if (
            origin.scheme not in {"http", "https"}
            or not origin.hostname
            or origin.username is not None
            or self.frontend_url != f"{origin.scheme}://{origin.netloc}"
            or any(character.isspace() or ord(character) < 32 for character in self.frontend_url)
            or "\\" in self.frontend_url
        ):
            raise ValueError("OPSPILOT_FRONTEND_URL must be a bare HTTP origin")
        if not self.session_cookie_secure and (
            not self.auth_local_development
            or origin.hostname not in {"localhost", "127.0.0.1", "::1"}
            or origin.scheme != "http"
        ):
            raise ValueError("Insecure cookies require explicit loopback development")
        if (
            self.google_redirect_uri
            and self.google_redirect_uri != self.frontend_url + CALLBACK_PATH
        ):
            raise ValueError("Google redirect URI must use the configured frontend callback")
        if self.google_configured and self.session_cookie_secure and origin.scheme != "https":
            raise ValueError("Secure Google login requires an HTTPS frontend origin")
        return self

    @property
    def google_configured(self) -> bool:
        return bool(
            self.google_client_id.strip()
            and self.google_client_secret.get_secret_value().strip()
            and self.google_redirect_uri
        )

    @field_validator("database_url", mode="before")
    @classmethod
    def empty_database_url(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            parse_postgres_url(value)
        return value

    def postgres_url(self) -> URL | None:
        return parse_postgres_url(self.database_url) if self.database_url is not None else None
