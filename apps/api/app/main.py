from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI

from app.adapters.gemini import GeminiAdapter, gemini_client
from app.adapters.google_oidc import GoogleOIDC
from app.api.auth import router as auth_router
from app.api.gemini import router as gemini_router
from app.api.health import router as health_router
from app.api.readiness import router as readiness_router
from app.core.logging import configure_logging
from app.core.settings import Settings
from app.db.database import create_database
from app.services.gemini import GeminiService


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = Settings()
    logger = configure_logging(settings.log_level)
    database = create_database(settings)
    app.state.database = database
    app.state.settings = settings
    app.state.google = (
        GoogleOIDC(
            settings.google_client_id,
            settings.google_client_secret.get_secret_value(),
            settings.google_redirect_uri,
        )
        if settings.google_configured
        else None
    )
    async with AsyncExitStack() as resources:
        if database is not None:
            resources.push_async_callback(database.engine.dispose)
        app.state.gemini = None
        if settings.gemini_api_key is not None and settings.gemini_model is not None:
            client = await resources.enter_async_context(gemini_client(settings))
            adapter = GeminiAdapter(
                client, settings.gemini_model, settings.gemini_max_output_tokens
            )
            app.state.gemini = GeminiService(adapter.generate, settings)
        logger.info("api_started")
        yield
    logger.info("api_stopped")


app = FastAPI(title="OpsPilot AI", version="0.1.0", lifespan=lifespan)
app.include_router(health_router)
app.include_router(readiness_router)
app.include_router(auth_router)
app.include_router(gemini_router)
