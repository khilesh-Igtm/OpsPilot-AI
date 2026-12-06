from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from app.adapters.demo import DemoProvider
from app.adapters.gemini import gemini_provider
from app.core.settings import Settings
from app.services.demo_tools import demo_registry
from app.services.llm import GenerationPolicy, LLMService
from app.services.tool_runner import ToolRunner


def generation_policy(settings: Settings) -> GenerationPolicy:
    return GenerationPolicy(
        timeout_seconds=settings.gemini_timeout_seconds,
        max_attempts=settings.gemini_max_attempts,
        retry_base_seconds=settings.gemini_retry_base_seconds,
        retry_max_seconds=settings.gemini_retry_max_seconds,
        concurrency=settings.gemini_concurrency,
        user_requests_per_minute=settings.gemini_user_requests_per_minute,
        requests_per_minute=settings.gemini_requests_per_minute,
    )


@asynccontextmanager
async def configured_llm(settings: Settings) -> AsyncIterator[LLMService | None]:
    if settings.llm_provider != "gemini":
        raise ValueError("Unsupported LLM provider")
    if settings.demo_mode:
        runner = ToolRunner(
            demo_registry(lambda: datetime(2026, 1, 1, tzinfo=UTC)),
            max_output_tokens=settings.gemini_max_output_tokens,
        )
        yield LLMService(
            DemoProvider(), generation_policy(settings), tool_runner=runner, mode="demo"
        )
        return
    if settings.gemini_api_key is None:
        yield None
        return
    async with gemini_provider(settings) as provider:
        runner = ToolRunner(demo_registry(), max_output_tokens=settings.gemini_max_output_tokens)
        yield LLMService(provider, generation_policy(settings), tool_runner=runner)
