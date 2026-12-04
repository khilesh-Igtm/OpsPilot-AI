import asyncio
from argparse import ArgumentParser
from uuid import uuid4

from pydantic import ValidationError

from app.adapters.gemini import GeminiAdapter, gemini_client
from app.core.settings import Settings
from app.schemas.gemini import GenerationError, GenerationRequest
from app.services.gemini import GeminiService


async def smoke() -> None:
    settings = Settings()
    if settings.gemini_api_key is None or settings.gemini_model is None:
        raise SystemExit("Set OPSPILOT_GEMINI_API_KEY and OPSPILOT_GEMINI_MODEL to opt in.")
    async with gemini_client(settings) as client:
        adapter = GeminiAdapter(client, settings.gemini_model, settings.gemini_max_output_tokens)
        service = GeminiService(adapter.generate, settings)
        await service.generate(uuid4(), GenerationRequest(prompt="Reply with one color name."))
    print("Gemini returned non-empty text for the synthetic smoke request.")


def main() -> None:
    parser = ArgumentParser(description="Run an opt-in Gemini Developer API smoke test.")
    parser.add_argument("--live", action="store_true", help="Send one synthetic prompt to Google.")
    if not parser.parse_args().live:
        parser.error("Pass --live to send a synthetic request to Google.")
    try:
        asyncio.run(smoke())
    except ValidationError:
        raise SystemExit("Invalid Gemini or application configuration.") from None
    except GenerationError as error:
        raise SystemExit(f"Gemini smoke failed ({error.code.value}).") from None


if __name__ == "__main__":
    main()
