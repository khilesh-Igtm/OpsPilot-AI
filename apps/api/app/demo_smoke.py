import asyncio
from uuid import uuid4

from app.core.llm import configured_llm
from app.core.settings import Settings
from app.schemas.llm import GenerationRequest


async def smoke() -> None:
    settings = Settings(demo_mode=True, gemini_api_key=None, gemini_model=None)
    async with configured_llm(settings) as service:
        assert service is not None
        owner = uuid4()
        text = await service.generate(owner, GenerationRequest(prompt="demo hello"))
        calculator = await service.run_tools(owner, GenerationRequest(prompt="demo calculate"))
        clock = await service.run_tools(owner, GenerationRequest(prompt="demo time"))
        workflow = await service.run_tools(owner, GenerationRequest(prompt="demo workflow"))
    if (
        text.text != "[demo] Hello from OpsPilot."
        or calculator.text != "[demo] 42"
        or calculator.tools_executed != ("calculate",)
        or clock.text != "[demo] 2026-01-01T00:00:00+00:00"
        or clock.tools_executed != ("get_current_time",)
        or workflow.text != "[demo] 126"
        or workflow.tools_executed != ("calculate", "calculate")
    ):
        raise SystemExit("Demo smoke received an unexpected result.")
    print("Verified credential-free demo text, calculator, clock, and dependent workflow.")


if __name__ == "__main__":
    asyncio.run(smoke())
