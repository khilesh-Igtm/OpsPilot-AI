import asyncio
from dataclasses import replace
from uuid import uuid4

import pytest

from app.schemas.llm import (
    FailureCode,
    FinishReason,
    GenerationError,
    GenerationRequest,
    GenerationResult,
    LLMProvider,
)
from app.services.llm import GenerationPolicy, LLMService
from tests.llm_fixture import ScriptedProvider

pytestmark = pytest.mark.anyio
POLICY = GenerationPolicy(
    timeout_seconds=5,
    max_attempts=3,
    retry_base_seconds=0.25,
    retry_max_seconds=0.3,
    concurrency=1,
    user_requests_per_minute=4,
    requests_per_minute=12,
)
REQUEST = GenerationRequest(prompt="Synthetic prompt")
RESULT = GenerationResult(text="Synthetic answer", finish_reason=FinishReason.STOP, usage=None)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_provider_contract_reuses_request_and_missing_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bounds: list[tuple[float, float]] = []

    def jitter(low: float, high: float) -> float:
        bounds.append((low, high))
        return 0

    monkeypatch.setattr("app.services.llm.uniform", jitter)
    fake = ScriptedProvider(
        GenerationError(FailureCode.TRANSIENT), GenerationError(FailureCode.TRANSIENT), RESULT
    )
    provider: LLMProvider = fake
    service = LLMService(provider, POLICY)
    assert await service.generate(uuid4(), REQUEST) == RESULT
    assert len(fake.requests) == 3 and all(request is REQUEST for request in fake.requests)
    assert bounds == [(0, 0.25), (0, 0.3)]


@pytest.mark.parametrize(
    "code",
    [
        FailureCode.DISABLED,
        FailureCode.CREDENTIALS,
        FailureCode.MODEL,
        FailureCode.QUOTA,
        FailureCode.TIMEOUT,
        FailureCode.BLOCKED,
        FailureCode.EMPTY,
        FailureCode.MALFORMED,
        FailureCode.REJECTED,
        FailureCode.UNAVAILABLE,
        FailureCode.AMBIGUOUS,
        FailureCode.UNEXPECTED,
    ],
)
async def test_permanent_and_ambiguous_errors_are_not_retried(code: FailureCode) -> None:
    fake = ScriptedProvider(GenerationError(code), RESULT)
    with pytest.raises(GenerationError) as failure:
        await LLMService(fake, POLICY).generate(uuid4(), REQUEST)
    assert failure.value.code is code
    assert fake.requests == [REQUEST]


async def test_retry_exhaustion_and_overall_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.services.llm.uniform", lambda _low, _high: 0)
    retries = ScriptedProvider(*(GenerationError(FailureCode.TRANSIENT) for _ in range(3)))
    with pytest.raises(GenerationError, match="^transient$"):
        await LLMService(retries, POLICY).generate(uuid4(), REQUEST)
    assert len(retries.requests) == 3

    monkeypatch.setattr("app.services.llm.uniform", lambda _low, high: high)
    slow_backoff = ScriptedProvider(GenerationError(FailureCode.TRANSIENT), RESULT)
    service = LLMService(slow_backoff, replace(POLICY, timeout_seconds=0.05))
    with pytest.raises(GenerationError, match="^timeout$"):
        await service.generate(uuid4(), REQUEST)
    assert slow_backoff.requests == [REQUEST]
    assert await service.generate(uuid4(), REQUEST) == RESULT


@pytest.mark.parametrize("during_backoff", [False, True])
async def test_cancellation_propagates_and_releases_capacity(
    during_backoff: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = asyncio.Event()
    interrupted = asyncio.Event()

    def jitter(_low: float, high: float) -> float:
        started.set()
        return high

    async def wait(_: GenerationRequest) -> GenerationResult:
        if during_backoff:
            raise GenerationError(FailureCode.TRANSIENT)
        started.set()
        try:
            await asyncio.Future[None]()
        finally:
            interrupted.set()
        raise AssertionError("Expected cancellation")

    monkeypatch.setattr("app.services.llm.uniform", jitter)
    fake = ScriptedProvider(wait, RESULT)
    service = LLMService(fake, POLICY)
    pending = asyncio.create_task(service.generate(uuid4(), REQUEST))
    try:
        await started.wait()
        with pytest.raises(GenerationError, match="^busy$") as failure:
            await service.generate(uuid4(), REQUEST)
        assert failure.value.retry_after == 1
    finally:
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
    assert interrupted.is_set() is (not during_backoff)
    assert fake.requests == [REQUEST]
    assert await service.generate(uuid4(), REQUEST) == RESULT


async def test_unexpected_provider_failure_is_sanitized(caplog: pytest.LogCaptureFixture) -> None:
    fake = ScriptedProvider(RuntimeError("synthetic sensitive detail"), RESULT)
    service = LLMService(fake, POLICY)
    with pytest.raises(GenerationError, match="^unexpected$") as failure:
        await service.generate(uuid4(), REQUEST)
    assert failure.value.__suppress_context__
    assert "llm_unexpected_provider_failure" in caplog.text
    assert "synthetic sensitive detail" not in caplog.text
    assert fake.requests == [REQUEST]
    assert await service.generate(uuid4(), REQUEST) == RESULT


async def test_deadline_and_capacity_release() -> None:
    started = asyncio.Event()

    async def wait(_: GenerationRequest) -> GenerationResult:
        started.set()
        await asyncio.Future[None]()
        raise AssertionError("Expected cancellation")

    service = LLMService(ScriptedProvider(wait, RESULT), replace(POLICY, timeout_seconds=0.1))
    account = uuid4()
    async with asyncio.TaskGroup() as group:

        async def test_timeout() -> None:
            with pytest.raises(GenerationError, match="^timeout$"):
                await service.generate(account, REQUEST)

        group.create_task(test_timeout())
        await started.wait()
        with pytest.raises(GenerationError, match="^busy$"):
            await service.generate(uuid4(), REQUEST)
    assert await service.generate(account, REQUEST) == RESULT


async def test_process_limit_slides_and_accounts_are_independent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 20.0
    monkeypatch.setattr("app.services.llm.monotonic", lambda: now)
    first, second = uuid4(), uuid4()
    service = LLMService(
        ScriptedProvider(RESULT, RESULT, RESULT),
        replace(POLICY, user_requests_per_minute=1, requests_per_minute=2),
    )
    await service.generate(first, REQUEST)
    with pytest.raises(GenerationError, match="^rate_limit$"):
        await service.generate(first, REQUEST)
    await service.generate(second, REQUEST)
    with pytest.raises(GenerationError, match="^rate_limit$"):
        await service.generate(uuid4(), REQUEST)
    now += 60
    await service.generate(first, REQUEST)
