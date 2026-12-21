from enum import StrEnum
from struct import Struct, iter_unpack
from typing import Protocol

from app.services.llm import RequestAdmission

SAMPLE_RATE = 16_000
MAX_SECONDS = 15
WAV_HEADER = Struct("<4sI4s4sIHHIIHH4sI")
MAX_WAV_BYTES = WAV_HEADER.size + MAX_SECONDS * SAMPLE_RATE * 2
MAX_SPEECH_BYTES = 576_044


class SpeechError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class SpeechCue(StrEnum):
    GMAIL_RESULTS = "gmail_results"
    CALENDAR_RESULTS = "calendar_results"
    SLOTS = "slots"
    REPLY_READY = "reply_ready"
    CONFIRM_WINDOW = "confirm_window"
    NO_SLOTS = "no_slots"


CUE_TEXT: dict[SpeechCue, str] = {
    SpeechCue.GMAIL_RESULTS: "The Gmail results are ready on screen.",
    SpeechCue.CALENDAR_RESULTS: "The Calendar results are ready on screen.",
    SpeechCue.SLOTS: "Review the suggested meeting times on screen.",
    SpeechCue.REPLY_READY: "A local reply proposal is ready to review. It has not been sent.",
    SpeechCue.CONFIRM_WINDOW: "Confirm the date and duration on screen before trying again.",
    SpeechCue.NO_SLOTS: "No meeting slot could be verified for this date.",
}


class SpeechToText(Protocol):
    async def transcribe(self, wav: bytes) -> str: ...


class TextToSpeech(Protocol):
    async def synthesize(self, text: str) -> bytes: ...


def validate_recording(wav: bytes) -> None:
    size = len(wav)
    data_size = size - WAV_HEADER.size
    if (
        not WAV_HEADER.size < size <= MAX_WAV_BYTES
        or data_size % 2
        or WAV_HEADER.unpack_from(wav)
        != (
            b"RIFF",
            size - 8,
            b"WAVE",
            b"fmt ",
            16,
            1,
            1,
            SAMPLE_RATE,
            SAMPLE_RATE * 2,
            2,
            16,
            b"data",
            data_size,
        )
    ):
        raise SpeechError("invalid_audio")
    if not any(abs(sample) >= 80 for (sample,) in iter_unpack("<h", memoryview(wav)[44:])):
        raise SpeechError("no_speech")


class SpeechService(RequestAdmission):
    def __init__(
        self, stt: SpeechToText, tts: TextToSpeech, *, timeout_seconds: float = 10
    ) -> None:
        super().__init__(
            timeout_seconds=timeout_seconds,
            concurrency=3,
            user_requests_per_minute=8,
            requests_per_minute=30,
        )
        self._stt = stt
        self._tts = tts

    async def transcribe(self, wav: bytes) -> str:
        validate_recording(wav)
        transcript = " ".join((await self._stt.transcribe(wav)).split())
        if not transcript:
            raise SpeechError("no_speech")
        if len(transcript) > 240:
            raise SpeechError("transcript_too_long")
        return transcript

    async def synthesize(self, cue: SpeechCue) -> bytes:
        return await self._tts.synthesize(CUE_TEXT[cue])
