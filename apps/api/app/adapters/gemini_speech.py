import json
from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from struct import unpack_from

import httpx2
from pydantic import SecretStr

from app.services.speech import MAX_SPEECH_BYTES, SpeechError

API = "https://generativelanguage.googleapis.com/v1beta/interactions"


class GeminiSpeech:
    def __init__(self, client: httpx2.AsyncClient, key: SecretStr) -> None:
        self._client = client
        self._headers = {
            "x-goog-api-key": key.get_secret_value(),
            "Api-Revision": "2026-05-20",
            "Accept-Encoding": "identity",
        }

    async def _generate(self, body: dict[str, object], limit: int) -> list[dict[str, object]]:
        try:
            async with self._client.stream(
                "POST", API, headers=self._headers, json={**body, "store": False}
            ) as response:
                if response.status_code == 429:
                    raise SpeechError("speech_quota")
                if response.status_code != 200:
                    raise SpeechError("speech_unavailable")
                if (
                    response.headers.get("content-type", "").split(";")[0].strip()
                    != "application/json"
                ):
                    raise SpeechError("invalid_speech_response")
                if response.headers.get("content-encoding", "identity") != "identity":
                    raise SpeechError("invalid_speech_response")
                data = bytearray()
                async for chunk in response.aiter_raw(chunk_size=8192):
                    if len(data) + len(chunk) > limit:
                        raise SpeechError("invalid_speech_response")
                    data.extend(chunk)
        except httpx2.TimeoutException:
            raise SpeechError("speech_timeout") from None
        except httpx2.HTTPError:
            raise SpeechError("speech_unavailable") from None
        try:
            payload = json.loads(data)
        except (ValueError, RecursionError):
            raise SpeechError("invalid_speech_response") from None
        if not isinstance(payload, dict) or payload.get("status") != "completed":
            raise SpeechError("invalid_speech_response")
        steps = payload.get("steps")
        if not isinstance(steps, list):
            raise SpeechError("invalid_speech_response")
        return [
            item
            for step in steps
            if isinstance(step, dict)
            and step.get("type") == "model_output"
            and isinstance(step.get("content"), list)
            for item in step["content"]
            if isinstance(item, dict)
        ]

    async def transcribe(self, wav: bytes) -> str:
        parts = await self._generate(
            {
                "model": "gemini-transcribe-1",
                "input": [
                    {
                        "type": "audio",
                        "mime_type": "audio/wav",
                        "data": b64encode(wav).decode("ascii"),
                    }
                ],
                "generation_config": {"transcription_config": {"language_codes": ["en-US"]}},
            },
            8192,
        )
        decoded: list[str] = []
        for item in parts:
            text = item.get("text")
            if item.get("type") == "text" and isinstance(text, str):
                decoded.append(text)
        return " ".join(decoded)

    async def synthesize(self, text: str) -> bytes:
        parts = await self._generate(
            {
                "model": "gemini-3.8-flash-lite-tts",
                "input": [{"type": "user_input", "content": [{"type": "text", "text": text}]}],
                "response_format": {"type": "audio", "mime_type": "audio/wav"},
                "generation_config": {"speech_config": [{"voice": "Kore"}]},
            },
            MAX_SPEECH_BYTES * 4 // 3 + 8192,
        )
        if (
            len(parts) != 1
            or parts[0].get("type") != "audio"
            or parts[0].get("mime_type") != "audio/wav"
        ):
            raise SpeechError("invalid_speech_response")
        data = parts[0].get("data")
        if not isinstance(data, str):
            raise SpeechError("invalid_speech_response")
        try:
            audio = b64decode(data, validate=True)
        except (Base64Error, ValueError):
            raise SpeechError("invalid_speech_response") from None
        if (
            not 44 < len(audio) <= MAX_SPEECH_BYTES
            or audio[:4] != b"RIFF"
            or audio[8:12] != b"WAVE"
            or unpack_from("<I", audio, 4)[0] != len(audio) - 8
        ):
            raise SpeechError("invalid_speech_response")
        return audio
