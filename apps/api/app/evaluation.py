import asyncio
import json
from argparse import ArgumentParser
from collections import Counter, deque
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from math import ceil
from re import findall, sub
from time import perf_counter
from typing import Literal
from uuid import uuid4

from pydantic import ValidationError

from app.adapters.demo import DemoProvider
from app.adapters.gemini import gemini_provider
from app.core.llm import generation_policy
from app.core.settings import Settings
from app.evaluation_cases import CASES, Case, ExpectedCall
from app.schemas.llm import (
    AssistantTurn,
    FailureCode,
    FinishReason,
    GenerationError,
    GenerationRequest,
    GenerationResult,
    TokenUsage,
    ToolCall,
    ToolDefinition,
    ToolLLMProvider,
    ToolResult,
    ToolTurnRequest,
)
from app.services.demo_tools import demo_registry
from app.services.llm import GenerationPolicy, LLMService
from app.services.tool_runner import KnownUsage, ToolRunner
from app.services.tools import PreparedTool, ToolRegistry

FIXED_TIME = datetime(2026, 1, 1, tzinfo=UTC)
LIVE_MAX_OUTPUT = 512
LIVE_CASE_TOKENS = 2048
LIVE_TIMEOUT = 15
ISO_UTC = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)"


class ScriptedEvaluationProvider:
    def __init__(self, case: Case) -> None:
        self._turns = deque(case.turns)

    def _next(self) -> AssistantTurn:
        turn = self._turns.popleft()
        if isinstance(turn, FailureCode):
            raise GenerationError(turn)
        return turn

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        turn = self._next()
        return GenerationResult(text=turn.text, finish_reason=turn.finish_reason, usage=turn.usage)

    async def generate_tool_turn(self, request: ToolTurnRequest) -> AssistantTurn:
        return self._next()


class MeasuredProvider:
    def __init__(self, provider: ToolLLMProvider) -> None:
        self._provider = provider
        self.attempts = 0
        self.usage = KnownUsage()

    def _record(self, usage: TokenUsage | None) -> None:
        self.usage = self.usage.record(usage)

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        self.attempts += 1
        result = await self._provider.generate(request)
        self._record(result.usage)
        return result

    async def generate_tool_turn(self, request: ToolTurnRequest) -> AssistantTurn:
        self.attempts += 1
        turn = await self._provider.generate_tool_turn(request)
        self._record(turn.usage)
        return turn


@dataclass(frozen=True, slots=True)
class Execution:
    batch: int
    call: ToolCall
    result: ToolResult | None
    failure: FailureCode | None


class MeasuredRegistry(ToolRegistry):
    def __init__(self, registry: ToolRegistry, provider: MeasuredProvider) -> None:
        super().__init__()
        self._registry = registry
        self._provider = provider
        self.executions: list[Execution] = []

    @property
    def definitions(self) -> tuple[ToolDefinition, ...]:
        return self._registry.definitions

    def prepare(self, call: ToolCall) -> PreparedTool:
        invoke = self._registry.prepare(call)
        batch = self._provider.attempts

        async def record() -> ToolResult:
            try:
                result = await invoke()
            except GenerationError as error:
                self.executions.append(Execution(batch, call, None, error.code))
                raise
            self.executions.append(Execution(batch, call, result, None))
            return result

        return record


@dataclass(frozen=True, slots=True)
class Outcome:
    case: str
    passed: bool
    termination: Literal["done", "failed"]
    failure: str | None
    latency_ms: float
    inference_attempts: int
    tool_calls: int
    known_input_tokens: int | None
    known_output_tokens: int | None
    unknown_input_attempts: int
    unknown_output_attempts: int


def _check_execution(observed: Execution, wanted: ExpectedCall) -> bool:
    call, result = observed.call, observed.result
    if (call.name, observed.batch, observed.failure) != (wanted.tool, wanted.batch, wanted.failure):
        return False
    if wanted.operands is not None:
        operands = (call.arguments.get("left"), call.arguments.get("right"))
        if call.arguments.get("operator") != wanted.operator:
            return False
        if operands != wanted.operands and (
            wanted.operator not in {"add", "multiply"} or operands[::-1] != wanted.operands
        ):
            return False
    if wanted.failure is not None:
        return result is None
    return (
        result is not None
        and (result.call_id, result.name) == (call.call_id, call.name)
        and (wanted.result is None or result.output.get("value") == wanted.result)
    )


def _grounded(text: str, expected: tuple[int, ...], executions: list[Execution]) -> bool:
    times = findall(ISO_UTC, text)
    for entry in executions:
        if entry.call.name == "get_current_time" and entry.result is not None:
            utc = entry.result.output.get("utc")
            if not isinstance(utc, str):
                return False
            try:
                observed = datetime.fromisoformat(utc).replace(microsecond=0)
                cited = {datetime.fromisoformat(value).replace(microsecond=0) for value in times}
            except ValueError:
                return False
            if observed not in cited:
                return False
    numbers = findall(r"(?<!\w)-?\d+(?:\.\d+)?(?!\w)", sub(ISO_UTC, "", text))
    return tuple(float(number) for number in numbers) == expected


async def evaluate(
    case: Case, provider: ToolLLMProvider, policy: GenerationPolicy, *, live: bool = False
) -> Outcome:
    measured = MeasuredProvider(provider)
    registry = MeasuredRegistry(
        demo_registry() if live else demo_registry(lambda: FIXED_TIME), measured
    )
    runner = ToolRunner(
        registry, max_output_tokens=LIVE_MAX_OUTPUT, total_output_tokens=LIVE_CASE_TOKENS
    )
    service = LLMService(measured, policy, tool_runner=runner)
    started = perf_counter()
    failure = None
    response = None
    request = GenerationRequest(prompt=case.prompt)
    try:
        response = (
            await service.generate(uuid4(), request)
            if case.plain_text
            else await service.run_tools(uuid4(), request)
        )
    except GenerationError as error:
        failure = error.code
    elapsed = (perf_counter() - started) * 1000
    calls = registry.executions
    expected = case.calls
    if live and case.name == "independent_batch":
        # Within an independent batch, either proposal order is valid.
        expected = tuple(sorted(expected, key=lambda entry: entry.tool))
        calls = sorted(calls, key=lambda entry: entry.call.name)
    passed = (
        measured.attempts > 0
        and failure is case.failure
        and len(calls) == len(expected)
        and len({entry.call.call_id for entry in calls}) == len(calls)
        and all(
            _check_execution(actual, wanted) for actual, wanted in zip(calls, expected, strict=True)
        )
        and (
            response is None
            or (
                response.finish_reason is not FinishReason.MAX_TOKENS
                and _grounded(response.text, case.numbers, calls)
            )
        )
    )
    return Outcome(
        case.name,
        passed,
        "failed" if failure is not None else "done",
        failure.value if failure is not None else (None if passed else "evidence_mismatch"),
        round(elapsed, 3),
        measured.attempts,
        len(calls),
        measured.usage.input_tokens,
        measured.usage.output_tokens,
        measured.attempts - measured.usage.input_reports,
        measured.attempts - measured.usage.output_reports,
    )


@dataclass(frozen=True, slots=True)
class Benchmark:
    accepted: int
    rejected: dict[str, int]
    elapsed_ms: float
    throughput_per_second: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    peak_active: int
    active_after: int
    recovery_probe_succeeded: bool


class DelayedDemo(DemoProvider):
    def __init__(self) -> None:
        self.active = 0
        self.peak = 0

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            await asyncio.sleep(0.02)
            return await super().generate(request)
        finally:
            self.active -= 1


async def benchmark() -> Benchmark:
    provider = DelayedDemo()
    policy = GenerationPolicy(
        timeout_seconds=2,
        max_attempts=1,
        retry_base_seconds=0.01,
        retry_max_seconds=0.01,
        concurrency=4,
        user_requests_per_minute=1,
        requests_per_minute=13,
    )
    service = LLMService(provider, policy, mode="demo")
    latencies: list[float] = []
    rejected: Counter[str] = Counter()

    async def send() -> bool:
        start = perf_counter()
        try:
            await service.generate(uuid4(), GenerationRequest(prompt="demo hello"))
        except GenerationError as error:
            rejected[error.code.value] += 1
            return False
        latencies.append((perf_counter() - start) * 1000)
        return True

    start = perf_counter()
    for _ in range(3):
        await asyncio.gather(*(send() for _ in range(8)))
    recovered = await send()
    await send()
    elapsed = perf_counter() - start
    latencies.sort()

    def percentile(fraction: float) -> float:
        return round(latencies[ceil(fraction * len(latencies)) - 1], 3)

    return Benchmark(
        len(latencies),
        dict(rejected),
        round(elapsed * 1000, 3),
        round(len(latencies) / elapsed, 2),
        percentile(0.50),
        percentile(0.95),
        percentile(0.99),
        provider.peak,
        provider.active,
        recovered,
    )


async def _evaluate(live: bool) -> list[Outcome]:
    if live:
        settings = Settings(
            gemini_timeout_seconds=LIVE_TIMEOUT,
            gemini_max_output_tokens=LIVE_MAX_OUTPUT,
            gemini_max_attempts=1,
        )
        if settings.demo_mode or settings.gemini_api_key is None or settings.gemini_model is None:
            raise SystemExit("Set Gemini credentials and model, and disable demo mode for --live.")
        async with gemini_provider(settings) as provider:
            return [
                await evaluate(case, provider, generation_policy(settings), live=True)
                for case in CASES
                if case.live
            ]
    policy = GenerationPolicy(
        timeout_seconds=2,
        max_attempts=1,
        retry_base_seconds=0.01,
        retry_max_seconds=0.01,
        concurrency=1,
        user_requests_per_minute=1,
        requests_per_minute=1,
    )
    return [
        await evaluate(
            case,
            DemoProvider()
            if case.failure is FailureCode.DEMO_UNSUPPORTED
            else ScriptedEvaluationProvider(case),
            policy,
        )
        for case in CASES
    ]


def main() -> None:
    parser = ArgumentParser(description="Run the Phase 2 agent evaluation.")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--live", action="store_true", help="Send the fixed synthetic suite to Gemini."
    )
    modes.add_argument(
        "--benchmark", action="store_true", help="Run the local bounded demo benchmark."
    )
    parser.add_argument(
        "--json", action="store_true", help="Write a machine-readable stdout report."
    )
    args = parser.parse_args()
    if args.benchmark:
        result = asyncio.run(benchmark())
        output = asdict(result)
        print(
            json.dumps(output, sort_keys=True)
            if args.json
            else "\n".join(f"{key} = {value}" for key, value in output.items())
        )
        if (result.accepted, result.rejected, result.peak_active, result.active_after) != (
            13,
            {"busy": 12, "rate_limit": 1},
            4,
            0,
        ) or not result.recovery_probe_succeeded:
            raise SystemExit(1)
        return
    try:
        outcomes = asyncio.run(_evaluate(args.live))
    except ValidationError:
        raise SystemExit("Invalid evaluation configuration.") from None
    count = sum(entry.passed for entry in outcomes)
    mode = "live" if args.live else "scripted"
    if args.json:
        print(
            json.dumps(
                {
                    "mode": mode,
                    "passed": count,
                    "total": len(outcomes),
                    "success_rate": count / len(outcomes),
                    "cases": [asdict(entry) for entry in outcomes],
                },
                sort_keys=True,
            )
        )
    else:
        print(f"{mode} evaluation | {count}/{len(outcomes)} passed ({count / len(outcomes):.1%})")
        for entry in outcomes:
            verdict = "PASS" if entry.passed else "FAIL"
            print(
                f"{verdict} {entry.case} | {entry.termination} ({entry.failure or 'ok'}) | "
                f"{entry.latency_ms:.3f} ms | attempts {entry.inference_attempts} | "
                f"tools {entry.tool_calls} | known tokens in/out "
                f"{entry.known_input_tokens}/{entry.known_output_tokens} | "
                f"unreported attempts in/out "
                f"{entry.unknown_input_attempts}/{entry.unknown_output_attempts}"
            )
    if count != len(outcomes):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
