from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

CALLBACK_PATH = "/api/auth/google/callback"
WORKSPACE_CALLBACK_PATH = "/api/connections/google/callback"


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
    workspace_client_id: str = ""
    workspace_client_secret: SecretStr = SecretStr("")
    workspace_token_key: SecretStr = SecretStr("")
    gmail_agent_enabled: bool = False
    calendar_agent_enabled: bool = False
    approvals_enabled: bool = False
    approvals_live_email: str = Field(default="", max_length=254)
    approvals_live_recipient: str = Field(default="", max_length=254)
    gmail_follow_up_hours: int = Field(default=72, ge=1, le=720)
    frontend_url: str = "http://127.0.0.1:3000"
    session_ttl_seconds: int = Field(default=604800, ge=60, le=2592000)
    session_idle_timeout_seconds: int = Field(default=86400, ge=2, le=2592000)
    session_activity_interval_seconds: int = Field(default=300, ge=1, le=86400)
    session_retention_seconds: int = Field(default=2592000, ge=0, le=31536000)
    session_cookie_secure: bool = True
    auth_local_development: bool = False
    llm_provider: Literal["gemini"] = "gemini"
    demo_mode: bool = False
    speech_provider: Literal["disabled", "gemini", "gemini-free-local"] = "disabled"
    speech_paid_approved: bool = False
    speech_free_tier_verified: bool = False
    speech_gemini_api_key: SecretStr | None = None
    checkpoint_key: SecretStr | None = None
    run_retention_seconds: int = Field(default=3600, ge=120, le=86400)
    gemini_api_key: SecretStr | None = None
    gemini_model: str | None = Field(default=None, pattern=r"^gemini-[a-z0-9][a-z0-9.-]{0,79}$")
    gemini_timeout_seconds: float = Field(default=20, ge=0.1, le=60)
    gemini_max_output_tokens: int = Field(default=512, ge=1, le=2048)
    gemini_max_attempts: int = Field(default=3, ge=1, le=4)
    gemini_retry_base_seconds: float = Field(default=0.25, gt=0, le=2)
    gemini_retry_max_seconds: float = Field(default=2, gt=0, le=5)
    gemini_concurrency: int = Field(default=4, ge=1, le=32)
    gemini_user_requests_per_minute: int = Field(default=4, ge=1, le=120)
    gemini_requests_per_minute: int = Field(default=12, ge=1, le=600)

    @field_validator("gemini_api_key", "gemini_model", "speech_gemini_api_key", mode="before")
    @classmethod
    def empty_gemini_setting(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip() or None
        return value

    @field_validator("gemini_api_key")
    @classmethod
    def validate_gemini_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            key = value.get_secret_value()
            if not key or len(key) > 512 or any(not 33 <= ord(char) <= 126 for char in key):
                raise ValueError("Invalid Gemini API key format")
        return value

    @model_validator(mode="after")
    def validate_speech(self) -> "Settings":
        if self.speech_provider == "gemini-free-local":
            origin = urlsplit(self.frontend_url)
            if (
                self.demo_mode
                or not self.auth_local_development
                or origin.hostname not in {"localhost", "127.0.0.1", "::1"}
                or not self.speech_free_tier_verified
                or self.speech_paid_approved
                or self.speech_gemini_api_key is not None
                or self.gemini_api_key is None
            ):
                raise ValueError(
                    "Local free speech requires a verified Free Tier project with billing "
                    "disabled, loopback development, and the existing Gemini key"
                )
        if self.speech_provider == "gemini":
            if (
                self.demo_mode
                or not self.speech_paid_approved
                or self.speech_gemini_api_key is None
            ):
                raise ValueError(
                    "Hosted speech requires explicit paid approval, a key and live mode"
                )
            key = self.speech_gemini_api_key.get_secret_value()
            if not 1 <= len(key) <= 512 or any(not 33 <= ord(char) <= 126 for char in key):
                raise ValueError("Invalid hosted speech API key format")
            if self.speech_gemini_api_key == self.gemini_api_key:
                raise ValueError("Hosted speech requires a key separate from text Gemini")
        return self

    @property
    def speech_key(self) -> SecretStr | None:
        if self.speech_provider == "gemini-free-local":
            return self.gemini_api_key
        if self.speech_provider == "gemini":
            return self.speech_gemini_api_key
        return None

    @model_validator(mode="after")
    def validate_gemini(self) -> "Settings":
        if self.gemini_api_key is not None and not self.gemini_model:
            raise ValueError("Set OPSPILOT_GEMINI_MODEL when enabling Gemini")
        if self.gemini_retry_base_seconds > self.gemini_retry_max_seconds:
            raise ValueError("Gemini base backoff cannot exceed its retry cap")
        if self.gemini_user_requests_per_minute > self.gemini_requests_per_minute:
            raise ValueError("Gemini account rate limit cannot exceed the process rate limit")
        return self

    @field_validator("checkpoint_key", mode="before")
    @classmethod
    def validate_checkpoint_key(cls, value: object) -> object:
        if value == "":
            return None
        if value is not None:
            key = value.get_secret_value() if isinstance(value, SecretStr) else value
            if (
                not isinstance(key, str)
                or len(key) != 64
                or any(char not in "0123456789abcdefABCDEF" for char in key)
            ):
                raise ValueError("Checkpoint key must contain 64 hex digits")
        return value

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

    @property
    def workspace_configured(self) -> bool:
        return bool(self.workspace_client_id)

    @model_validator(mode="after")
    def validate_workspace(self) -> "Settings":
        key = self.workspace_token_key.get_secret_value()
        configured = (
            bool(self.workspace_client_id.strip()),
            bool(self.workspace_client_secret.get_secret_value().strip()),
            bool(key),
        )
        if any(configured) and (
            not all(configured)
            or not self.google_configured
            or self.workspace_client_id.strip() == self.google_client_id.strip()
            or len(key) != 64
            or any(character not in "0123456789abcdefABCDEF" for character in key)
            or (
                self.checkpoint_key is not None
                and key.lower() == self.checkpoint_key.get_secret_value().lower()
            )
        ):
            raise ValueError(
                "Configure Workspace with a separate client and a separate 32-byte key"
            )
        return self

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
