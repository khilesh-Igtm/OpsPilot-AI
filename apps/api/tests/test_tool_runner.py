import asyncio
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from langsmith import tracing_context
from langsmith.utils import tracing_is_enabled
from pydantic import BaseModel, JsonValue

from app.core.settings import Settings
from app.schemas.llm import (
    AssistantTurn,
    FailureCode,
    FinishReason,
    GenerationError,
    GenerationRequest,
    GenerationResult,
    TokenUsage,
    ToolCall,
    ToolTurnRequest,
)
from app.services.demo_tools import demo_registry
from app.services.llm import LLMService
from app.services.tool_runner import KnownUsage, ToolRunner
from app.services.tools import ToolPolicy, ToolRegistry
from app.tool_smoke import smoke
from tests.test_llm import POLICY

pytestmark = pytest.mark.anyio
PROMPT = GenerationRequest(prompt="Synthetic arithmetic")
FINAL = AssistantTurn("42", FinishReason.STOP)
CALC = ToolCall("call-add", "calculate", {"left": 23, "right": 19, "operator": "add"})
CLOCK = ToolCall("call-time", "get_current_time", {})
type Step = AssistantTurn | Exception | Callable[[], Awaitable[AssistantTurn]]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class ToolProvider:
    def __init__(self, *steps: Step) -> None:
        self.steps = deque(steps)
        self.requests: list[ToolTurnRequest] = []

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        return GenerationResult(text="text", finish_reason=None, usage=None)

    async def generate_tool_turn(self, request: ToolTurnRequest) -> AssistantTurn:
        self.requests.append(request)
        step = self.steps.popleft()
        if isinstance(step, Exception):
            raise step
        if callable(step):
            return await step()
        return step


@pytest.mark.parametrize("interim_text", ["", "I will calculate that."])
async def test_turn_order_correlation_and_opaque_metadata(interim_text: str) -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    adapter_turn = AssistantTurn(interim_text, calls=(CALC, CLOCK), continuation=b"opaque")
    provider = ToolProvider(adapter_turn, FINAL)
    runner = ToolRunner(demo_registry(lambda: now), max_output_tokens=100)
    result = await LLMService(provider, POLICY, tool_runner=runner).run_tools(uuid4(), PROMPT)
    assert result.text == "42"
    assert result.tools_executed == ("calculate", "get_current_time")
    assert provider.requests[0].history == ()
    (exchange,) = provider.requests[1].history
    assert exchange.assistant is adapter_turn
    assert exchange.assistant.continuation == b"opaque"
    assert [(item.name, item.call_id, item.output) for item in exchange.results] == [
        ("calculate", "call-add", {"value": 42.0}),
        ("get_current_time", "call-time", {"utc": "2026-01-01T00:00:00+00:00"}),
    ]


async def test_text_only_finishes_without_tools() -> None:
    provider = ToolProvider(FINAL)
    result = await LLMService(
        provider, POLICY, tool_runner=ToolRunner(demo_registry(), max_output_tokens=100)
    ).run_tools(uuid4(), PROMPT)
    assert result.text == "42"
    assert result.tools_executed == ()


@pytest.mark.parametrize(
    ("call", "code"),
    [
        (ToolCall("x", "unknown", {}), FailureCode.TOOL_DENIED),
        (ToolCall("", "get_current_time", {}), FailureCode.TOOL_CALL),
        (ToolCall("x", "get_current_time", {"extra": 1}), FailureCode.TOOL_ARGUMENTS),
        (ToolCall("x", "get_current_time", {"extra": "x" * 2048}), FailureCode.TOOL_ARGUMENTS),
        (CLOCK, FailureCode.TOOL_CALL),
    ],
)
async def test_rejects_invalid_batch_before_any_execution(
    call: ToolCall, code: FailureCode
) -> None:
    def clock() -> datetime:
        pytest.fail("Invalid batch executed its first tool")

    provider = ToolProvider(AssistantTurn("", calls=(CLOCK, call)))
    service = LLMService(
        provider, POLICY, tool_runner=ToolRunner(demo_registry(clock), max_output_tokens=100)
    )
    with pytest.raises(GenerationError) as failure:
        await service.run_tools(uuid4(), PROMPT)
    assert failure.value.code is code
    assert len(provider.requests) == 1


@pytest.mark.parametrize(
    ("left", "right", "operator"),
    [
        (1, 0, "divide"),
        (1_000_000_000_000, 2, "multiply"),
        (1, 1e-300, "divide"),
        (1, float("inf"), "add"),
        (1, float("nan"), "add"),
        ("1", 2, "add"),
        (True, 2, "add"),
        (1, 2, "power"),
    ],
)
async def test_calculator_rejects_out_of_policy_arithmetic(
    left: JsonValue,
    right: JsonValue,
    operator: str,
) -> None:
    call = ToolCall("x", "calculate", {"left": left, "right": right, "operator": operator})
    with pytest.raises(GenerationError, match="^tool_arguments$"):
        await demo_registry().prepare(call)()


class Args(BaseModel):
    pass


class Result(BaseModel):
    value: str


async def test_registry_denies_writes_and_duplicate_registrations() -> None:
    registry = ToolRegistry()

    async def execute(_: Args) -> Result:
        pytest.fail("Denied tool ran")

    registry.register("write", "Test only", Args, Result, execute, policy=ToolPolicy.SIDE_EFFECTING)
    with pytest.raises(ValueError, match="duplicate"):
        registry.register("write", "Test only", Args, Result, execute, policy=ToolPolicy.READ_ONLY)
    assert registry.definitions == ()
    with pytest.raises(GenerationError, match="^tool_denied$"):
        registry.prepare(ToolCall("x", "write", {}))


@pytest.mark.parametrize(
    ("mode", "code"),
    [
        ("failure", FailureCode.TOOL_EXECUTION),
        ("too_large", FailureCode.TOOL_EXECUTION),
        ("timeout", FailureCode.TOOL_TIMEOUT),
    ],
)
async def test_execution_errors_are_bounded_sanitized_and_not_retried(
    mode: str,
    code: FailureCode,
) -> None:
    registry = ToolRegistry(timeout_seconds=0.02)
    executions = 0

    async def execute(_: Args) -> Result:
        nonlocal executions
        executions += 1
        if mode == "failure":
            raise RuntimeError("synthetic private detail")
        if mode == "timeout":
            await asyncio.Future[None]()
        return Result(value="x" * 2048)

    registry.register("probe", "Test only", Args, Result, execute, policy=ToolPolicy.READ_ONLY)
    provider = ToolProvider(AssistantTurn("", calls=(ToolCall("x", "probe", {}),)))
    service = LLMService(provider, POLICY, tool_runner=ToolRunner(registry, max_output_tokens=100))
    with pytest.raises(GenerationError) as failure:
        await service.run_tools(uuid4(), PROMPT)
    assert failure.value.code is code
    assert "synthetic private detail" not in str(failure.value)
    assert executions == len(provider.requests) == 1


@pytest.mark.parametrize(("limit", "expected_attempts"), [("round", 2), ("call", 1), ("token", 1)])
async def test_run_budgets_stop_before_excess_calls(limit: str, expected_attempts: int) -> None:
    provider = ToolProvider(
        AssistantTurn("", calls=(CALC, CLOCK) if limit == "call" else (CALC,)),
        AssistantTurn("", calls=(CLOCK,)),
    )
    runner = ToolRunner(
        demo_registry(),
        max_output_tokens=100,
        max_rounds=1 if limit == "round" else 3,
        max_calls=1 if limit == "call" else 6,
        total_output_tokens=100 if limit == "token" else 8192,
    )
    with pytest.raises(GenerationError, match="^tool_budget$"):
        await LLMService(provider, POLICY, tool_runner=runner).run_tools(uuid4(), PROMPT)
    assert len(provider.requests) == expected_attempts


@pytest.mark.parametrize("final_budget", [210, 300])
async def test_follow_up_retry_reuses_results_and_reserves_budget(
    final_budget: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.services.llm.uniform", lambda _low, _high: 0)
    times = 0

    def clock() -> datetime:
        nonlocal times
        times += 1
        return datetime(2026, 1, 1, tzinfo=UTC)

    provider = ToolProvider(
        AssistantTurn("", calls=(CLOCK,)), GenerationError(FailureCode.TRANSIENT), FINAL
    )
    runner = ToolRunner(
        demo_registry(clock), max_output_tokens=100, total_output_tokens=final_budget
    )
    result = await LLMService(provider, POLICY, tool_runner=runner).run_tools(uuid4(), PROMPT)
    assert result.text == "42"
    assert times == 1
    assert [turn.max_output_tokens for turn in provider.requests] == [100, 100, final_budget - 200]
    assert provider.requests[1].history == provider.requests[2].history


async def test_repeated_id_across_rounds_and_truncated_calls_are_rejected() -> None:
    runner = ToolRunner(demo_registry(), max_output_tokens=100)
    for turns in (
        (AssistantTurn("", calls=(CALC,)), AssistantTurn("", calls=(CALC,))),
        (AssistantTurn("", FinishReason.MAX_TOKENS, calls=(CALC,)),),
    ):
        service = LLMService(ToolProvider(*turns), POLICY, tool_runner=runner)
        with pytest.raises(GenerationError, match="^tool_call$"):
            await service.run_tools(uuid4(), PROMPT)


@pytest.mark.parametrize("cancel", [True, False])
async def test_cancellation_or_overall_deadline_releases_shared_capacity(cancel: bool) -> None:
    started = asyncio.Event()
    stopped = asyncio.Event()
    registry = ToolRegistry(timeout_seconds=5)

    async def execute(_: Args) -> Result:
        started.set()
        try:
            await asyncio.Future[None]()
        finally:
            stopped.set()
        raise AssertionError("Expected interruption")

    registry.register("probe", "Test only", Args, Result, execute, policy=ToolPolicy.READ_ONLY)
    provider = ToolProvider(AssistantTurn("", calls=(ToolCall("x", "probe", {}),)))
    service = LLMService(
        provider,
        replace(POLICY, timeout_seconds=2 if cancel else 0.1),
        tool_runner=ToolRunner(registry, max_output_tokens=100),
    )
    task = asyncio.create_task(service.run_tools(uuid4(), PROMPT))
    await started.wait()
    with pytest.raises(GenerationError, match="^busy$"):
        await service.generate(uuid4(), PROMPT)
    if cancel:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        with pytest.raises(GenerationError, match="^timeout$"):
            await task
    assert stopped.is_set()
    assert (await service.generate(uuid4(), PROMPT)).text == "text"


async def test_graph_completes_three_rounds_and_distinguishes_unknown_usage() -> None:
    runner = ToolRunner(demo_registry(), max_output_tokens=100)
    turns = ToolProvider(
        GenerationError(FailureCode.TRANSIENT),
        AssistantTurn("", usage=TokenUsage(input_tokens=0), calls=(CALC,)),
        AssistantTurn("", calls=(CLOCK,)),
        AssistantTurn(
            "", usage=TokenUsage(input_tokens=12), calls=(replace(CALC, call_id="third"),)
        ),
        replace(FINAL, usage=TokenUsage(output_tokens=0)),
    )

    async def infer(make_request: Callable[[], ToolTurnRequest]) -> AssistantTurn:
        try:
            return await turns.generate_tool_turn(make_request())
        except GenerationError as error:
            assert error.retryable
            return await turns.generate_tool_turn(make_request())

    state = await runner._run_graph(PROMPT, infer, deadline=asyncio.get_running_loop().time() + 5)
    assert state["status"] == "done"
    assert state["rounds"] == state["calls"] == 3
    assert state["seen"] == {"call-add", "call-time", "third"}
    assert state["pending"] is None
    assert state["attempts"] == 5
    assert state["remaining_tokens"] == 8192 - 500
    assert state["usage"] == KnownUsage(
        input_tokens=12, output_tokens=0, input_reports=2, output_reports=1
    )
    assert KnownUsage().record(TokenUsage(input_tokens=0)) == KnownUsage(
        input_tokens=0, input_reports=1
    )
    assert KnownUsage().record(TokenUsage()) == KnownUsage()
    assert state["final"] is not None
    assert state["final"].usage == TokenUsage(output_tokens=0)
    assert state["final"].tools_executed == ("calculate", "get_current_time", "calculate")
    assert turns.requests[0].history == turns.requests[1].history == ()
    assert [len(request.history) for request in turns.requests] == [0, 0, 1, 2, 3]


async def test_compiled_graph_isolates_concurrent_accounts() -> None:
    both_started = asyncio.Event()

    class ConcurrentProvider(ToolProvider):
        async def generate_tool_turn(self, request: ToolTurnRequest) -> AssistantTurn:
            value = int(request.prompt)
            if not request.history:
                self.requests.append(request)
                if len(self.requests) == 2:
                    both_started.set()
                await both_started.wait()
                return AssistantTurn(
                    "",
                    calls=(
                        ToolCall(
                            "shared",
                            "calculate",
                            {
                                "left": value,
                                "right": 1,
                                "operator": "add",
                            },
                        ),
                    ),
                    continuation=request.prompt.encode(),
                )
            (exchange,) = request.history
            (result,) = exchange.results
            assert exchange.assistant.continuation == request.prompt.encode()
            assert result.call_id == "shared"
            assert result.output == {"value": float(value + 1)}
            return AssistantTurn(str(value + 1))

    service = LLMService(
        ConcurrentProvider(),
        replace(POLICY, concurrency=2, requests_per_minute=2, timeout_seconds=5),
        tool_runner=ToolRunner(demo_registry(), max_output_tokens=100),
    )
    first, second = await asyncio.gather(
        service.run_tools(uuid4(), GenerationRequest(prompt="10")),
        service.run_tools(uuid4(), GenerationRequest(prompt="20")),
    )
    assert (first.text, second.text) == ("11", "21")


async def test_graph_recursion_has_controlled_error_and_releases_capacity() -> None:
    provider = ToolProvider(AssistantTurn("", calls=(CALC,)), FINAL)
    service = LLMService(
        provider,
        POLICY,
        tool_runner=ToolRunner(demo_registry(), max_output_tokens=100, recursion_limit=1),
    )
    with pytest.raises(GenerationError, match="^tool_budget$"):
        await service.run_tools(uuid4(), PROMPT)
    assert len(provider.requests) == 1
    assert (await service.generate(uuid4(), PROMPT)).text == "text"


async def test_graph_suppresses_external_tracing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "true")

    async def provider_turn() -> AssistantTurn:
        assert not tracing_is_enabled()
        return FINAL

    with tracing_context(enabled=True):
        assert tracing_is_enabled()
        service = LLMService(
            ToolProvider(provider_turn),
            POLICY,
            tool_runner=ToolRunner(demo_registry(), max_output_tokens=100),
        )
        assert (await service.run_tools(uuid4(), PROMPT)).text == "42"
        assert tracing_is_enabled()


async def test_tool_smoke_exercises_graph(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    provider = ToolProvider(AssistantTurn("", calls=(CALC,)), FINAL)

    @asynccontextmanager
    async def configured(_: Settings) -> AsyncIterator[LLMService]:
        yield LLMService(
            provider, POLICY, tool_runner=ToolRunner(demo_registry(), max_output_tokens=100)
        )

    monkeypatch.setattr("app.tool_smoke.configured_llm", configured)
    await smoke()
    assert "Verified calculator execution" in capsys.readouterr().out
    assert provider.requests[1].history[0].results[0].output == {"value": 42.0}
