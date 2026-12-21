import argparse
import asyncio
import base64
import binascii
import io
import re
import sys
import wave

import httpx2
from pydantic import ValidationError

from app.adapters.gemini_speech import GeminiSpeech
from app.core.settings import Settings
from app.services.speech import MAX_WAV_BYTES, SAMPLE_RATE, SpeechCue, SpeechError, SpeechService


def wav_from_stdin() -> bytes:
    limit = (MAX_WAV_BYTES + 4096) * 4 // 3 + 8
    encoded = sys.stdin.buffer.read(limit + 1)
    if len(encoded) > limit:
        raise ValueError("Synthetic smoke input exceeds the limit")
    audio = base64.b64decode(encoded.strip(), validate=True)
    with wave.open(io.BytesIO(audio), "rb") as source:
        if (
            source.getnchannels() != 1
            or source.getsampwidth() != 2
            or source.getframerate() != SAMPLE_RATE
            or source.getnframes() * 2 + 44 > MAX_WAV_BYTES
        ):
            raise ValueError("Expected a short mono 16 kHz, 16-bit synthetic WAV")
        frames = source.readframes(source.getnframes())
    canonical = io.BytesIO()
    with wave.open(canonical, "wb") as output:
        output.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        output.writeframes(frames)
    return canonical.getvalue()


async def smoke(settings: Settings, wav: bytes) -> bool:
    key = settings.speech_key
    assert settings.speech_provider == "gemini-free-local" and key is not None
    async with httpx2.AsyncClient(timeout=8, trust_env=False, follow_redirects=False) as client:
        provider = GeminiSpeech(client, key)
        service = SpeechService(provider, provider)
        stt_ok = False
        tts_ok = False
        try:
            async with asyncio.timeout(10):
                transcript = await service.transcribe(wav)
            stt_ok = bool(re.search(r"\bsummari[sz]e unread\b", transcript.casefold()))
            print("STT passed: expected synthetic command" if stt_ok else "STT transcript mismatch")
        except (SpeechError, TimeoutError) as error:
            print("STT failed:", error.code if isinstance(error, SpeechError) else "deadline")
        try:
            async with asyncio.timeout(10):
                audio = await service.synthesize(SpeechCue.GMAIL_RESULTS)
            tts_ok = bool(audio)
            print(f"TTS passed: {len(audio)} bytes of WAV")
        except (SpeechError, TimeoutError) as error:
            print("TTS failed:", error.code if isinstance(error, SpeechError) else "deadline")
        return stt_ok and tts_ok


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Opt-in Gemini Free Tier speech smoke. Pipe base64 synthetic WAV data."
    )
    parser.add_argument("--live", action="store_true", help="send synthetic audio to Gemini")
    args = parser.parse_args()
    if not args.live:
        parser.error("pass --live after checking the key's project has billing disabled")
    try:
        settings = Settings()
        if settings.speech_provider != "gemini-free-local":
            raise ValueError("Select gemini-free-local after verifying the project tier")
        wav = wav_from_stdin()
    except (ValidationError, ValueError, binascii.Error, EOFError, wave.Error):
        print("Smoke blocked: check local Free Tier settings and the synthetic WAV format.")
        return 2
    return 0 if asyncio.run(smoke(settings, wav)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
