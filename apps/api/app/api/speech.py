import asyncio
from time import perf_counter
from typing import cast

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict
from starlette.requests import ClientDisconnect

from app.api.authentication import PRIVATE, settings_for
from app.api.authorization import CurrentOwner, OwnerMutation
from app.api.workspace_read import read_command, read_error, workspace_read_errors
from app.services.speech import MAX_WAV_BYTES, SpeechCue, SpeechError, SpeechService

router = APIRouter(prefix="/api/v1/speech", tags=["speech"])


class CueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    cue: SpeechCue


class Transcript(BaseModel):
    text: str


def speech_service(request: Request) -> SpeechService | None:
    return cast(SpeechService | None, getattr(request.app.state, "speech", None))


def service_or_disabled(request: Request) -> SpeechService:
    service = speech_service(request)
    if service is None:
        raise read_error(503, "speech_disabled")
    return service


async def read_wav(request: Request) -> bytes:
    if request.headers.getlist("content-type") != ["audio/wav"]:
        raise read_error(415, "invalid_media_type")
    body = bytearray()
    try:
        async with asyncio.timeout(3):
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_WAV_BYTES:
                    raise read_error(413, "audio_too_large")
                body.extend(chunk)
    except TimeoutError:
        raise read_error(408, "body_timeout") from None
    except ClientDisconnect:
        raise read_error(422, "invalid_audio") from None
    return bytes(body)


def speech_http_error(error: SpeechError) -> HTTPException:
    status = {
        "invalid_audio": 422,
        "no_speech": 422,
        "transcript_too_long": 422,
        "speech_quota": 429,
        "speech_timeout": 504,
        "speech_unavailable": 503,
    }.get(error.code, 502)
    return read_error(status, error.code)


def speech_timing(started: float) -> dict[str, str]:
    return {**PRIVATE, "Server-Timing": f"speech;dur={(perf_counter() - started) * 1000:.1f}"}


@router.get("/status")
async def status(request: Request, response: Response, _: CurrentOwner) -> dict[str, bool]:
    response.headers.update(PRIVATE)
    enabled = speech_service(request) is not None
    return {
        "enabled": enabled,
        "synthetic_only": enabled and settings_for(request).speech_provider == "gemini-free-local",
    }


@router.post("/transcribe")
async def transcribe(request: Request, response: Response, owner: OwnerMutation) -> Transcript:
    service = service_or_disabled(request)
    try:
        with workspace_read_errors():
            async with service.admission(owner.scope.user_id):
                wav = await read_wav(request)
                started = perf_counter()
                text = await service.transcribe(wav)
    except SpeechError as error:
        raise speech_http_error(error) from None
    response.headers.update(speech_timing(started))
    return Transcript(text=text)


@router.post("/synthesize", response_class=Response)
async def synthesize(request: Request, owner: OwnerMutation) -> Response:
    service = service_or_disabled(request)
    command = await read_command(request, CueRequest, limit=128)
    started = perf_counter()
    try:
        with workspace_read_errors():
            async with service.admission(owner.scope.user_id):
                audio = await service.synthesize(command.cue)
    except SpeechError as error:
        raise speech_http_error(error) from None
    return Response(
        audio,
        media_type="audio/wav",
        headers={**speech_timing(started), "X-Content-Type-Options": "nosniff"},
    )
