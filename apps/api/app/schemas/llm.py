from dataclasses import dataclass, field
from enum import StrEnum
from typing import Annotated, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, JsonValue, WithJsonSchema, field_validator

MAX_PROMPT_CHARS = 8_000


class GenerationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    prompt: str = Field(min_length=1, max_length=MAX_PROMPT_CHARS, repr=False)

    @field_validator("prompt")
    @classmethod
    def validate_prompt(cls, value: str) -> str:
        value.encode("utf-8")
        if not (prompt := value.strip()):
            raise ValueError("Prompt is empty")
        return prompt


class TokenUsage(BaseModel):
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)
    thinking_tokens: int | None = Field(default=None, ge=0)


class FinishReason(StrEnum):
    STOP = "STOP"
    MAX_TOKENS = "MAX_TOKENS"


class GenerationResult(BaseModel):
    text: str = Field(repr=False)
    # Keep the Phase 2.1 OpenAPI field a nullable string.
    finish_reason: Annotated[FinishReason, WithJsonSchema({"type": "string"})] | None = Field(
        title="Finish Reason"
    )
    usage: TokenUsage | None


class LLMProvider(Protocol):
    async def generate(self, request: GenerationRequest) -> GenerationResult:
        """Make one inference attempt and raise a normalized GenerationError on failure."""
        ...


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: str
    description: str
    arguments_schema: dict[str, object]


@dataclass(frozen=True, slots=True)
class ToolCall:
    call_id: str
    name: str
    arguments: dict[str, JsonValue] = field(repr=False)


@dataclass(frozen=True, slots=True)
class AssistantTurn:
    text: str = field(repr=False)
    finish_reason: FinishReason | None = None
    usage: TokenUsage | None = None
    calls: tuple[ToolCall, ...] = ()
    continuation: bytes | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class ToolResult:
    call_id: str
    name: str
    output: dict[str, JsonValue] = field(repr=False)


@dataclass(frozen=True, slots=True)
class ToolExchange:
    assistant: AssistantTurn
    results: tuple[ToolResult, ...]


@dataclass(frozen=True, slots=True)
class ToolTurnRequest:
    prompt: str = field(repr=False)
    tools: tuple[ToolDefinition, ...]
    history: tuple[ToolExchange, ...] = field(repr=False)
    max_output_tokens: int
    system_instruction: str = field(repr=False)


class ToolRunResult(GenerationResult):
    tools_executed: tuple[str, ...]


@runtime_checkable
class ToolLLMProvider(LLMProvider, Protocol):
    async def generate_tool_turn(self, request: ToolTurnRequest) -> AssistantTurn:
        """Make one inference attempt without executing any tool."""
        ...


class FailureCode(StrEnum):
    DISABLED = "disabled"
    DEMO_UNSUPPORTED = "demo_unsupported"
    CREDENTIALS = "credentials"
    MODEL = "model_unavailable"
    QUOTA = "quota"
    TIMEOUT = "timeout"
    BLOCKED = "blocked"
    EMPTY = "empty"
    MALFORMED = "malformed"
    REJECTED = "rejected"
    UNAVAILABLE = "unavailable"
    TRANSIENT = "transient"
    AMBIGUOUS = "ambiguous"
    UNEXPECTED = "unexpected"
    RATE_LIMIT = "rate_limit"
    BUSY = "busy"
    TOOL_CALL = "tool_call"
    TOOL_DENIED = "tool_denied"
    TOOL_ARGUMENTS = "tool_arguments"
    TOOL_EXECUTION = "tool_execution"
    TOOL_TIMEOUT = "tool_timeout"
    TOOL_BUDGET = "tool_budget"


class GenerationError(Exception):
    def __init__(self, code: FailureCode, *, retry_after: int = 0) -> None:
        super().__init__(code.value)
        self.code = code
        self.retry_after = retry_after

    @property
    def retryable(self) -> bool:
        return self.code is FailureCode.TRANSIENT
