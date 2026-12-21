import httpx2
import pytest
from fastapi import FastAPI

from app.api.speech import router
from app.core.settings import Settings
from app.db.database import Database
from app.services.speech import SpeechService
from tests.integration.test_authorization import add_caller
from tests.oidc_fixture import ORIGIN, FakeGoogle
from tests.test_speech import FakeSpeech, recording

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]
BASE = "/api/v1/speech"


async def test_speech_session_origin_scope_and_fixed_cues(database: Database) -> None:
    app = FastAPI()
    app.include_router(router)
    app.state.database = database
    app.state.google = FakeGoogle().provider()
    app.state.settings = Settings(
        frontend_url=ORIGIN,
        auth_local_development=True,
        session_cookie_secure=False,
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url=ORIGIN
    ) as client:
        assert (await client.get(BASE + "/status")).status_code == 401
        assert (await client.post(BASE + "/transcribe")).status_code == 401
        owner = await add_caller(database, client, "voice-synthetic-owner")
        assert (await client.get(BASE + "/status")).json() == {
            "enabled": False,
            "synthetic_only": False,
        }
        assert (await client.post(BASE + "/transcribe", headers=owner.headers)).status_code == 503
        fake = FakeSpeech()
        app.state.speech = SpeechService(fake, fake)
        assert (await client.get(BASE + "/status")).json() == {
            "enabled": True,
            "synthetic_only": False,
        }
        headers = owner.headers | {"Content-Type": "audio/wav"}
        payload = recording()
        assert (await client.post(BASE + "/transcribe", content=payload)).status_code == 403
        assert (
            await client.post(
                BASE + "/transcribe",
                content=payload,
                headers=headers | {"origin": "https://alien.test"},
            )
        ).status_code == 403
        assert (
            await client.post(
                BASE + "/transcribe",
                content=b"x" * 480_045,
                headers=headers,
            )
        ).status_code == 413
        assert (
            await client.post(
                BASE + "/synthesize",
                headers=owner.headers,
                json={"cue": "gmail_results", "text": "synthetic private content"},
            )
        ).status_code == 422
        assert fake.inputs == []
        transcript = await client.post(BASE + "/transcribe", content=payload, headers=headers)
        assert transcript.json() == {"text": "Summarize unread"}
        assert "no-store" in transcript.headers["Cache-Control"]
        audio = await client.post(
            BASE + "/synthesize", headers=owner.headers, json={"cue": "gmail_results"}
        )
        assert audio.status_code == 200
        assert audio.headers["Content-Type"] == "audio/wav"
        assert audio.headers["Server-Timing"].startswith("speech;dur=")
        assert "no-store" in audio.headers["Cache-Control"]
        assert fake.inputs == [payload, "The Gmail results are ready on screen."]
