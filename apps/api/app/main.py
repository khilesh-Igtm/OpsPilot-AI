from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.health import router as health_router
from app.api.readiness import router as readiness_router
from app.core.logging import configure_logging
from app.core.settings import Settings
from app.db.database import create_database


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = Settings()
    logger = configure_logging(settings.log_level)
    database = create_database(settings)
    app.state.database = database
    logger.info("api_started")
    try:
        yield
    finally:
        if database is not None:
            await database.engine.dispose()
        logger.info("api_stopped")


app = FastAPI(title="OpsPilot AI", version="0.1.0", lifespan=lifespan)
app.include_router(health_router)
app.include_router(readiness_router)
