import asyncio
from argparse import ArgumentParser
from uuid import uuid4

from pydantic import ValidationError

from app.api.llm import FAILURES
from app.core.llm import configured_llm
from app.core.settings import Settings
from app.schemas.llm import GenerationError, GenerationRequest


async def smoke() -> None:
    settings = Settings()
    if settings.demo_mode:
        raise SystemExit("Disable demo mode before running a live Gemini smoke.")
    async with configured_llm(settings) as service:
        if service is None:
            raise SystemExit("Set OPSPILOT_GEMINI_API_KEY and OPSPILOT_GEMINI_MODEL to opt in.")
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
        _, code, _ = FAILURES[error.code]
        raise SystemExit(f"Gemini smoke failed ({code}).") from None


if __name__ == "__main__":
    main()
