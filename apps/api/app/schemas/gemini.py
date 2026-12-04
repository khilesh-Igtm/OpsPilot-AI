from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator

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


class GenerationResult(BaseModel):
    text: str = Field(repr=False)
    finish_reason: str | None
    usage: TokenUsage | None


class FailureCode(StrEnum):
    DISABLED = "gemini_disabled"
    CREDENTIALS = "gemini_credentials"
    MODEL = "gemini_model_unavailable"
    QUOTA = "gemini_quota"
    TIMEOUT = "gemini_timeout"
    BLOCKED = "gemini_blocked"
    EMPTY = "gemini_empty"
    MALFORMED = "gemini_malformed"
    REJECTED = "gemini_rejected"
    UNAVAILABLE = "gemini_unavailable"
    RATE_LIMIT = "generation_rate_limit"
    BUSY = "generation_busy"


class GenerationError(Exception):
    def __init__(self, code: FailureCode, *, retryable: bool = False, retry_after: int = 0) -> None:
        super().__init__(code.value)
        self.code = code
        self.retryable = retryable
        self.retry_after = retry_after
