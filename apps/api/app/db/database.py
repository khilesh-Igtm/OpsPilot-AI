from asyncio import timeout
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Annotated, cast

from fastapi import Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.settings import Settings


@dataclass(frozen=True, slots=True)
class Database:
    engine: AsyncEngine
    sessions: async_sessionmaker[AsyncSession]
    readiness_timeout_seconds: float

    async def check_connectivity(self) -> None:
        async with timeout(self.readiness_timeout_seconds), self.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))


def create_database(settings: Settings) -> Database | None:
    url = settings.postgres_url()
    if url is None:
        return None

    engine = create_async_engine(
        url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_seconds,
        pool_pre_ping=settings.db_pool_pre_ping,
        connect_args={"connect_timeout": settings.db_connect_timeout_seconds},
        hide_parameters=True,
    )
    return Database(
        engine,
        async_sessionmaker(engine, expire_on_commit=False),
        settings.db_readiness_timeout_seconds,
    )


def get_database(request: Request) -> Database | None:
    return cast(Database | None, request.app.state.database)


async def get_db_session(request: Request) -> AsyncGenerator[AsyncSession, None]:
    database = get_database(request)
    if database is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    async with database.sessions() as session:
        yield session


DatabaseSession = Annotated[AsyncSession, Depends(get_db_session)]
