from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from re import fullmatch
from typing import Literal, TypedDict, cast

from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context

from app.schemas.llm import (
    AssistantTurn,
    FailureCode,
    FinishReason,
    GenerationError,
    GenerationRequest,
    TokenUsage,
    ToolExchange,
    ToolRunResult,
    ToolTurnRequest,
)
from app.services.tools import ToolRegistry

type InferTurn = Callable[[Callable[[], ToolTurnRequest]], Awaitable[AssistantTurn]]


@dataclass(frozen=True, slots=True)
class KnownUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    input_reports: int = 0
    output_reports: int = 0

    def record(self, usage: TokenUsage | None) -> KnownUsage:
        if usage is None:
            return self
        input_count, output_count = usage.input_tokens, usage.output_tokens
        return KnownUsage(
            self.input_tokens if input_count is None else (self.input_tokens or 0) + input_count,
            self.output_tokens
            if output_count is None
            else (self.output_tokens or 0) + output_count,
            self.input_reports + (input_count is not None),
            self.output_reports + (output_count is not None),
        )


class AgentState(TypedDict):
    prompt: GenerationRequest
    history: tuple[ToolExchange, ...]
    pending: AssistantTurn | None
    seen: frozenset[str]
    rounds: int
    calls: int
    remaining_tokens: int
    attempts: int
    usage: KnownUsage
    deadline: float
    status: Literal["infer", "execute", "done", "failed"]
    failure: FailureCode | None
    final: ToolRunResult | None


class RunContext(TypedDict):
    infer: InferTurn


def _after_inference(state: AgentState) -> Literal["execute", "end"]:
    return "execute" if state["status"] == "execute" else "end"


def _after_execution(state: AgentState) -> Literal["infer", "end"]:
    return "infer" if state["status"] == "infer" else "end"


def _check_deadline(deadline: float) -> None:
    if asyncio.get_running_loop().time() >= deadline:
        raise GenerationError(FailureCode.TIMEOUT)


class ToolRunner:
    def __init__(
        self,
        registry: ToolRegistry,
        *,
        max_output_tokens: int,
        total_output_tokens: int = 8_192,
        max_rounds: int = 3,
        max_calls: int = 6,
        recursion_limit: int = 8,
    ) -> None:
        self._registry = registry
        self._max_output_tokens = max_output_tokens
        self._total_output_tokens = total_output_tokens
        self._max_rounds = max_rounds
        self._max_calls = max_calls
        self._recursion_limit = recursion_limit

        graph = StateGraph(AgentState, context_schema=RunContext)
        graph.add_node("infer", self._infer)
        graph.add_node("execute", self._execute)
        graph.add_edge(START, "infer")
        graph.add_conditional_edges("infer", _after_inference, {"execute": "execute", "end": END})
        graph.add_conditional_edges("execute", _after_execution, {"infer": "infer", "end": END})
        self._graph = graph.compile()

    async def run(
        self, prompt: GenerationRequest, infer: InferTurn, *, deadline: float
    ) -> ToolRunResult:
        state = await self._run_graph(prompt, infer, deadline=deadline)
        if state["failure"] is not None:
            raise GenerationError(state["failure"])
        if state["final"] is None:
            raise GenerationError(FailureCode.UNEXPECTED)
        return state["final"]

    async def _run_graph(
        self, prompt: GenerationRequest, infer: InferTurn, *, deadline: float
    ) -> AgentState:
        initial = AgentState(
            prompt=prompt,
            history=(),
            pending=None,
            seen=frozenset(),
            rounds=0,
            calls=0,
            remaining_tokens=self._total_output_tokens,
            attempts=0,
            usage=KnownUsage(),
            deadline=deadline,
            status="infer",
            failure=None,
            final=None,
        )
        try:
            # Ignore both environment-enabled tracing and any inherited LangSmith parent.
            with tracing_context(enabled=False, parent="ignore"):
                result = await self._graph.ainvoke(
                    initial,
                    context={"infer": infer},
                    config={"recursion_limit": self._recursion_limit, "callbacks": []},
                )
                return cast(AgentState, result)
        except GraphRecursionError:
            raise GenerationError(FailureCode.TOOL_BUDGET) from None
        except TimeoutError:
            raise
        except Exception:
            raise GenerationError(FailureCode.UNEXPECTED) from None

    async def _infer(self, state: AgentState, runtime: Runtime[RunContext]) -> AgentState:
        remaining, attempts = state["remaining_tokens"], state["attempts"]

        def next_attempt() -> ToolTurnRequest:
            nonlocal remaining, attempts
            _check_deadline(state["deadline"])
            limit = min(self._max_output_tokens, remaining)
            if limit <= 0:
                raise GenerationError(FailureCode.TOOL_BUDGET)
            # Reserve before every dispatch, including retries with unknown usage.
            remaining -= limit
            attempts += 1
            return ToolTurnRequest(
                state["prompt"].prompt, self._registry.definitions, state["history"], limit
            )

        try:
            turn = await runtime.context["infer"](next_attempt)
            state = {
                **state,
                "remaining_tokens": remaining,
                "attempts": attempts,
                "usage": state["usage"].record(turn.usage),
            }
            _check_deadline(state["deadline"])
            if turn.calls:
                return {**state, "pending": turn, "status": "execute"}
            if not (text := turn.text.strip()):
                raise GenerationError(FailureCode.EMPTY)
            final = ToolRunResult(
                text=text,
                finish_reason=turn.finish_reason,
                usage=turn.usage,
                tools_executed=tuple(
                    result.name for exchange in state["history"] for result in exchange.results
                ),
            )
            return {**state, "status": "done", "final": final}
        except GenerationError as error:
            return {
                **state,
                "remaining_tokens": remaining,
                "attempts": attempts,
                "status": "failed",
                "failure": error.code,
            }

    async def _execute(self, state: AgentState) -> AgentState:
        try:
            _check_deadline(state["deadline"])
            turn = state["pending"]
            if turn is None:
                raise GenerationError(FailureCode.UNEXPECTED)
            if (
                state["rounds"] >= self._max_rounds
                or state["calls"] + len(turn.calls) > self._max_calls
                or state["remaining_tokens"] == 0
            ):
                raise GenerationError(FailureCode.TOOL_BUDGET)
            if turn.finish_reason is FinishReason.MAX_TOKENS:
                raise GenerationError(FailureCode.TOOL_CALL)
            if any(not fullmatch(r"[!-~]{1,128}", call.call_id) for call in turn.calls):
                raise GenerationError(FailureCode.TOOL_CALL)
            ids = frozenset(call.call_id for call in turn.calls)
            if len(ids) != len(turn.calls) or not state["seen"].isdisjoint(ids):
                raise GenerationError(FailureCode.TOOL_CALL)

            # Validate the whole batch before running its first tool.
            prepared = tuple(self._registry.prepare(call) for call in turn.calls)
            results = []
            for run in prepared:
                _check_deadline(state["deadline"])
                results.append(await run())
            return {
                **state,
                "history": (*state["history"], ToolExchange(turn, tuple(results))),
                "pending": None,
                "seen": state["seen"] | ids,
                "rounds": state["rounds"] + 1,
                "calls": state["calls"] + len(results),
                "status": "infer",
            }
        except GenerationError as error:
            return {**state, "pending": None, "status": "failed", "failure": error.code}
