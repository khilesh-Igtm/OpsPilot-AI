import asyncio
from argparse import ArgumentParser
from re import search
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
        result = await service.run_tools(
            uuid4(),
            GenerationRequest(
                prompt="Use the calculate tool to add 23 and 19. Reply with the result as digits."
            ),
        )
    if "calculate" not in result.tools_executed or not search(r"(?<!\d)42(?!\d)", result.text):
        raise SystemExit("Tool smoke did not verify calculator execution and the final answer.")
    print("Verified calculator execution and the final synthetic answer.")


def main() -> None:
    parser = ArgumentParser(description="Run an opt-in Gemini tool-calling smoke test.")
    parser.add_argument("--live", action="store_true", help="Send a synthetic prompt to Google.")
    if not parser.parse_args().live:
        parser.error("Pass --live to send a synthetic request to Google.")
    try:
        asyncio.run(smoke())
    except ValidationError:
        raise SystemExit("Invalid Gemini or application configuration.") from None
    except GenerationError as error:
        _, code, _ = FAILURES[error.code]
        raise SystemExit(f"Tool smoke failed ({code}).") from None


if __name__ == "__main__":
    main()
