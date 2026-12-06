from app.schemas.llm import (
    AssistantTurn,
    FailureCode,
    FinishReason,
    GenerationError,
    GenerationRequest,
    GenerationResult,
    ToolCall,
    ToolTurnRequest,
)

TEXT_PROMPT = "demo hello"
CALC_PROMPT = "demo calculate"
TIME_PROMPT = "demo time"
WORKFLOW_PROMPT = "demo workflow"


class DemoProvider:
    async def generate(self, request: GenerationRequest) -> GenerationResult:
        if request.prompt.casefold() != TEXT_PROMPT:
            raise GenerationError(FailureCode.DEMO_UNSUPPORTED)
        return GenerationResult(
            text="[demo] Hello from OpsPilot.", finish_reason=FinishReason.STOP, usage=None
        )

    async def generate_tool_turn(self, request: ToolTurnRequest) -> AssistantTurn:
        prompt = request.prompt.casefold()
        if prompt == TEXT_PROMPT:
            return AssistantTurn("[demo] Hello from OpsPilot.", FinishReason.STOP)
        if prompt not in {CALC_PROMPT, TIME_PROMPT, WORKFLOW_PROMPT}:
            raise GenerationError(FailureCode.DEMO_UNSUPPORTED)
        if not request.history:
            if prompt == TIME_PROMPT:
                return AssistantTurn("", calls=(ToolCall("demo-clock", "get_current_time", {}),))
            return AssistantTurn(
                "",
                calls=(
                    ToolCall(
                        "demo-add",
                        "calculate",
                        {"left": 23, "right": 19, "operator": "add"},
                    ),
                ),
            )
        (result,) = request.history[-1].results
        if prompt == TIME_PROMPT:
            return AssistantTurn(f"[demo] {result.output['utc']}", FinishReason.STOP)
        value = result.output["value"]
        if not isinstance(value, (int, float)):
            raise GenerationError(FailureCode.MALFORMED)
        if prompt == WORKFLOW_PROMPT and len(request.history) == 1:
            return AssistantTurn(
                "",
                calls=(
                    ToolCall(
                        "demo-multiply",
                        "calculate",
                        {"left": value, "right": 3, "operator": "multiply"},
                    ),
                ),
            )
        return AssistantTurn(f"[demo] {value:g}", FinishReason.STOP)
