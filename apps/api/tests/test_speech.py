import asyncio
import json
from base64 import b64encode
from pathlib import Path
from uuid import uuid4

import httpx2
import pytest
from pydantic import SecretStr, ValidationError

from app.adapters.gemini_speech import GeminiSpeech
from app.core.settings import Settings
from app.schemas.llm import FailureCode, GenerationError
from app.services.speech import (
    MAX_WAV_BYTES,
    WAV_HEADER,
    SpeechCue,
    SpeechError,
    SpeechService,
    validate_recording,
)


def recording(sample: bytes = b"\x00\x01", frames: int = 3200) -> bytes:
    data = sample * frames
    return (
        WAV_HEADER.pack(
            b"RIFF",
            len(data) + 36,
            b"WAVE",
            b"fmt ",
            16,
            1,
            1,
            16000,
            32000,
            2,
            16,
            b"data",
            len(data),
        )
        + data
    )


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (b"document", "invalid_audio"),
        (recording()[:-1], "invalid_audio"),
        (recording(b"\x00\x00"), "no_speech"),
        (recording(frames=(MAX_WAV_BYTES - 44) // 2 + 1), "invalid_audio"),
    ],
)
def test_only_bounded_audible_pcm_is_accepted(body: bytes, code: str) -> None:
    with pytest.raises(SpeechError, match=code):
        validate_recording(body)


def test_paid_speech_is_separate_and_explicit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    for name in ("SPEECH_PROVIDER", "SPEECH_PAID_APPROVED", "SPEECH_GEMINI_API_KEY", "DEMO_MODE"):
        monkeypatch.delenv("OPSPILOT_" + name, raising=False)
    assert Settings().speech_provider == "disabled"
    secret = SecretStr("synthetic-key")
    with pytest.raises(ValidationError, match="explicit paid approval"):
        Settings(speech_provider="gemini", speech_gemini_api_key=secret)
    with pytest.raises(ValidationError, match="live mode"):
        Settings(
            speech_provider="gemini",
            speech_paid_approved=True,
            speech_gemini_api_key=secret,
            demo_mode=True,
        )
    assert (
        Settings(
            speech_provider="gemini",
            speech_paid_approved=True,
            speech_gemini_api_key=secret,
        ).speech_provider
        == "gemini"
    )


def test_free_speech_verification_is_scoped_to_loopback_without_paid_approval(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    config = Settings(
        speech_provider="gemini-free-local",
        speech_free_tier_verified=True,
        auth_local_development=True,
        gemini_api_key=SecretStr("synthetic-key"),
        gemini_model="gemini-synthetic",
    )
    assert config.speech_key == config.gemini_api_key
    for overrides in (
        {"speech_free_tier_verified": False},
        {"speech_paid_approved": True},
        {"speech_gemini_api_key": SecretStr("other-key")},
        {"frontend_url": "https://public.example"},
        {"auth_local_development": False},
        {"demo_mode": True},
        {"gemini_api_key": None},
    ):
        with pytest.raises(ValidationError, match="Local free speech"):
            Settings.model_validate(config.model_dump() | overrides)


class FakeSpeech:
    def __init__(self) -> None:
        self.inputs: list[bytes | str] = []

    async def transcribe(self, wav: bytes) -> str:
        self.inputs.append(wav)
        return "  Summarize   unread  "

    async def synthesize(self, text: str) -> bytes:
        self.inputs.append(text)
        return recording()


@pytest.mark.anyio
async def test_speech_separates_transcript_from_fixed_playback() -> None:
    provider = FakeSpeech()
    service = SpeechService(provider, provider)
    wav = recording()
    assert await service.transcribe(wav) == "Summarize unread"
    assert await service.synthesize(SpeechCue.REPLY_READY) == wav
    assert provider.inputs == [
        wav,
        "A local reply proposal is ready to review. It has not been sent.",
    ]


@pytest.mark.anyio
async def test_admission_releases_slot_after_deadline_and_limits_accounts() -> None:
    provider = FakeSpeech()
    service = SpeechService(provider, provider, timeout_seconds=0.02)
    caller = uuid4()
    with pytest.raises(GenerationError) as timeout:
        async with service.admission(caller):
            await asyncio.sleep(1)
    assert timeout.value.code is FailureCode.TIMEOUT
    for _ in range(7):
        async with service.admission(caller):
            pass
    with pytest.raises(GenerationError) as throttle:
        async with service.admission(caller):
            pytest.fail("Should be limited")
    assert throttle.value.code is FailureCode.RATE_LIMIT
    async with service.admission(uuid4()):
        pass


@pytest.mark.anyio
async def test_adapter_sends_stateless_audio_and_fixed_speech_only() -> None:
    wav = recording()

    def receive(request: httpx2.Request) -> httpx2.Response:
        assert request.url.host == "generativelanguage.googleapis.com"
        assert not request.url.query
        assert request.headers["x-goog-api-key"] == "synthetic-key"
        data = json.loads(request.content)
        assert data["store"] is False
        assert "tools" not in data
        if data["model"] == "gemini-transcribe-1":
            assert data["input"] == [
                {"type": "audio", "mime_type": "audio/wav", "data": b64encode(wav).decode()}
            ]
            item = {"type": "text", "text": "Summarize unread"}
        else:
            assert data["model"] == "gemini-3.8-flash-lite-tts"
            assert (
                data["input"][0]["content"][0]["text"] == "The Gmail results are ready on screen."
            )
            item = {"type": "audio", "mime_type": "audio/wav", "data": b64encode(wav).decode()}
        payload = {"status": "completed", "steps": [{"type": "model_output", "content": [item]}]}
        return httpx2.Response(
            200,
            headers={"Content-Type": "application/json"},
            stream=httpx2.ByteStream(json.dumps(payload).encode()),
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(receive)) as client:
        speaker = GeminiSpeech(client, SecretStr("synthetic-key"))
        service = SpeechService(speaker, speaker)
        assert await service.transcribe(wav) == "Summarize unread"
        assert await service.synthesize(SpeechCue.GMAIL_RESULTS) == wav


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("status", "data", "code"),
    [
        (429, b"private upstream detail", "speech_quota"),
        (401, b"private upstream detail", "speech_unavailable"),
        (200, b"malformed", "invalid_speech_response"),
        (200, b"x" * 8193, "invalid_speech_response"),
    ],
)
async def test_adapter_sanitizes_or_bounds_failures(status: int, data: bytes, code: str) -> None:
    def receive(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            status, headers={"Content-Type": "application/json"}, stream=httpx2.ByteStream(data)
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(receive)) as client:
        with pytest.raises(SpeechError, match=f"^{code}$"):
            await GeminiSpeech(client, SecretStr("synthetic-key")).transcribe(recording())
