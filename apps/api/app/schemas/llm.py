from enum import StrEnum
from typing import Annotated, Protocol

from pydantic import BaseModel, ConfigDict, Field, WithJsonSchema, field_validator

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


class FailureCode(StrEnum):
    DISABLED = "disabled"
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


class GenerationError(Exception):
    def __init__(self, code: FailureCode, *, retry_after: int = 0) -> None:
        super().__init__(code.value)
        self.code = code
        self.retry_after = retry_after

    @property
    def retryable(self) -> bool:
        return self.code is FailureCode.TRANSIENT
