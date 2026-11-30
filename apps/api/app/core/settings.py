from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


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
