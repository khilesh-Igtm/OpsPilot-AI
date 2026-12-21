from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

import httpx2
from fastapi import FastAPI

from app.adapters.approval_google import GoogleApprovalProvider
from app.adapters.calendar import GoogleCalendar
from app.adapters.checkpoint import CheckpointCipher
from app.adapters.gemini_speech import GeminiSpeech
from app.adapters.gmail import GoogleGmail
from app.adapters.google_oidc import GoogleOIDC
from app.adapters.google_workspace import GoogleWorkspace
from app.api.approvals import router as approvals_router
from app.api.auth import router as auth_router
from app.api.calendar import router as calendar_router
from app.api.dashboard import router as dashboard_router
from app.api.gmail import router as gmail_router
from app.api.health import router as health_router
from app.api.llm import router as llm_router
from app.api.readiness import router as readiness_router
from app.api.runs import router as runs_router
from app.api.speech import router as speech_router
from app.api.workspace import router as workspace_router
from app.core.llm import configured_llm
from app.core.logging import configure_logging
from app.core.settings import WORKSPACE_CALLBACK_PATH, Settings
from app.db.database import create_database
from app.repositories.approvals import ApprovalRepository
from app.repositories.runs import RunRepository
from app.repositories.workspace import WorkspaceRepository
from app.services.approvals import ApprovalService
from app.services.calendar import CalendarService
from app.services.gmail import GmailService
from app.services.runs import RunService
from app.services.speech import SpeechService
from app.services.workspace import WorkspaceCipher, WorkspaceService


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = Settings()
    logger = configure_logging(settings.log_level)
    database = create_database(settings)
    app.state.database = database
    app.state.settings = settings
    workspace = (
        WorkspaceService(
            WorkspaceRepository(database),
            GoogleWorkspace(
                settings.workspace_client_id,
                settings.workspace_client_secret,
                settings.frontend_url + WORKSPACE_CALLBACK_PATH,
            ),
            WorkspaceCipher(bytes.fromhex(settings.workspace_token_key.get_secret_value())),
        )
        if database is not None and settings.workspace_configured
        else None
    )
    app.state.workspace = workspace
    app.state.runs = (
        RunService(
            RunRepository(database),
            CheckpointCipher(bytes.fromhex(settings.checkpoint_key.get_secret_value())),
            settings.run_retention_seconds,
        )
        if database is not None and settings.checkpoint_key is not None
        else None
    )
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
        app.state.gmail = None
        app.state.calendar = None
        app.state.approvals = None
        app.state.speech = None
        speech_key = settings.speech_key
        if database is not None and speech_key is not None:
            speech_client = await resources.enter_async_context(
                httpx2.AsyncClient(timeout=8, trust_env=False, follow_redirects=False)
            )
            speech = GeminiSpeech(speech_client, speech_key)
            app.state.speech = SpeechService(speech, speech)
        if (
            database is not None
            and settings.approvals_enabled
            and settings.checkpoint_key is not None
            and (settings.demo_mode or settings.auth_local_development)
        ):
            write_client = await resources.enter_async_context(
                httpx2.AsyncClient(timeout=3, trust_env=False, follow_redirects=False)
            )
            app.state.approvals = ApprovalService(
                ApprovalRepository(database),
                CheckpointCipher(bytes.fromhex(settings.checkpoint_key.get_secret_value())),
                workspace,
                GoogleApprovalProvider(write_client),
                demo=settings.demo_mode,
                live_email=settings.approvals_live_email,
                live_recipient=settings.approvals_live_recipient,
            )
        if workspace is not None and (
            settings.gmail_agent_enabled or settings.calendar_agent_enabled
        ):
            client = await resources.enter_async_context(
                httpx2.AsyncClient(timeout=2.5, trust_env=False, follow_redirects=False)
            )
            gmail = GoogleGmail(client) if settings.gmail_agent_enabled else None
            if gmail is not None:
                app.state.gmail = GmailService(gmail, workspace, settings.gmail_follow_up_hours)
            if settings.calendar_agent_enabled:
                app.state.calendar = CalendarService(GoogleCalendar(client), workspace, gmail)
        app.state.llm = await resources.enter_async_context(configured_llm(settings))
        logger.info("api_started")
        yield
    logger.info("api_stopped")


app = FastAPI(title="OpsPilot AI", version="0.1.0", lifespan=lifespan)
app.include_router(health_router)
app.include_router(readiness_router)
app.include_router(auth_router)
app.include_router(llm_router)
app.include_router(runs_router)
app.include_router(workspace_router)
app.include_router(gmail_router)
app.include_router(calendar_router)
app.include_router(approvals_router)
app.include_router(speech_router)
app.include_router(dashboard_router)
