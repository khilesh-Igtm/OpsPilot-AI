from collections.abc import Awaitable, Callable
from re import fullmatch

from app.schemas.llm import (
    AssistantTurn,
    FailureCode,
    FinishReason,
    GenerationError,
    GenerationRequest,
    ToolExchange,
    ToolRunResult,
    ToolTurnRequest,
)
from app.services.tools import ToolRegistry

type InferTurn = Callable[[Callable[[], ToolTurnRequest]], Awaitable[AssistantTurn]]


class ToolRunner:
    def __init__(
        self,
        registry: ToolRegistry,
        *,
        max_output_tokens: int,
        total_output_tokens: int = 8_192,
        max_rounds: int = 3,
        max_calls: int = 6,
    ) -> None:
        self._registry = registry
        self._max_output_tokens = max_output_tokens
        self._total_output_tokens = total_output_tokens
        self._max_rounds = max_rounds
        self._max_calls = max_calls

    async def run(self, prompt: GenerationRequest, infer: InferTurn) -> ToolRunResult:
        remaining = self._total_output_tokens
        history: list[ToolExchange] = []
        seen: set[str] = set()
        executed: list[str] = []
        definitions = self._registry.definitions

        def next_attempt() -> ToolTurnRequest:
            nonlocal remaining
            limit = min(self._max_output_tokens, remaining)
            if limit <= 0:
                raise GenerationError(FailureCode.TOOL_BUDGET)
            # Reserve before every attempt. Failed or unmetered attempts cannot reclaim budget.
            remaining -= limit
            return ToolTurnRequest(prompt.prompt, definitions, tuple(history), limit)

        for round_number in range(self._max_rounds + 1):
            turn = await infer(next_attempt)
            if not turn.calls:
                if not (text := turn.text.strip()):
                    raise GenerationError(FailureCode.EMPTY)
                return ToolRunResult(
                    text=text,
                    finish_reason=turn.finish_reason,
                    usage=turn.usage,
                    tools_executed=tuple(executed),
                )
            if (
                round_number == self._max_rounds
                or len(seen) + len(turn.calls) > self._max_calls
                or remaining == 0
            ):
                raise GenerationError(FailureCode.TOOL_BUDGET)
            if turn.finish_reason is FinishReason.MAX_TOKENS:
                raise GenerationError(FailureCode.TOOL_CALL)
            if any(not fullmatch(r"[!-~]{1,128}", call.call_id) for call in turn.calls):
                raise GenerationError(FailureCode.TOOL_CALL)
            ids = {call.call_id for call in turn.calls}
            if len(ids) != len(turn.calls) or not seen.isdisjoint(ids):
                raise GenerationError(FailureCode.TOOL_CALL)

            # Reject a malformed batch before executing any of its calls.
            prepared = tuple(self._registry.prepare(call) for call in turn.calls)
            seen.update(ids)
            results = []
            for run in prepared:
                result = await run()
                results.append(result)
                executed.append(result.name)
            history.append(ToolExchange(turn, tuple(results)))

        raise GenerationError(FailureCode.TOOL_BUDGET)
