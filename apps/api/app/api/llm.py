import asyncio
from typing import cast

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import ValidationError
from starlette.requests import ClientDisconnect

from app.api.authentication import PRIVATE
from app.api.authorization import OwnerMutation
from app.schemas.llm import FailureCode, GenerationError, GenerationRequest, GenerationResult
from app.services.llm import LLMService

router = APIRouter(prefix="/api/v1/llm", tags=["generation"])
MAX_BODY_BYTES = 64 * 1024
UNAVAILABLE = (503, "gemini_unavailable", "Text generation is temporarily unavailable.")
FAILURES: dict[FailureCode, tuple[int, str, str]] = {
    FailureCode.DISABLED: (503, "gemini_disabled", "Text generation is not configured."),
    FailureCode.CREDENTIALS: (
        503,
        "gemini_credentials",
        "Text generation credentials are unavailable.",
    ),
    FailureCode.MODEL: (503, "gemini_model_unavailable", "The configured model is unavailable."),
    FailureCode.QUOTA: (429, "gemini_quota", "The text generation provider quota is exhausted."),
    FailureCode.TIMEOUT: (504, "gemini_timeout", "Text generation timed out."),
    FailureCode.BLOCKED: (422, "gemini_blocked", "The provider blocked this generation."),
    FailureCode.EMPTY: (502, "gemini_empty", "The provider returned no text."),
    FailureCode.MALFORMED: (
        502,
        "gemini_malformed",
        "The provider returned an unexpected response.",
    ),
    FailureCode.REJECTED: (502, "gemini_rejected", "The provider rejected the generation request."),
    FailureCode.UNAVAILABLE: UNAVAILABLE,
    FailureCode.TRANSIENT: UNAVAILABLE,
    FailureCode.AMBIGUOUS: UNAVAILABLE,
    FailureCode.UNEXPECTED: UNAVAILABLE,
    FailureCode.RATE_LIMIT: (
        429,
        "generation_rate_limit",
        "Too many generation requests. Try again later.",
    ),
    FailureCode.BUSY: (
        503,
        "generation_busy",
        "Text generation is at capacity. Try again shortly.",
    ),
}


def _error(status: int, code: str, message: str, *, retry_after: int = 0) -> HTTPException:
    headers = {**PRIVATE}
    if retry_after:
        headers["Retry-After"] = str(retry_after)
    return HTTPException(status, detail={"code": code, "message": message}, headers=headers)


async def _read_prompt(request: Request) -> GenerationRequest:
    media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if media_type != "application/json":
        raise _error(415, "generation_media_type", "Use application/json.")

    data = bytearray()
    try:
        async with asyncio.timeout(5):
            async for chunk in request.stream():
                if len(data) + len(chunk) > MAX_BODY_BYTES:
                    raise _error(413, "generation_body_too_large", "The request body is too large.")
                data.extend(chunk)
        return GenerationRequest.model_validate_json(data)
    except TimeoutError:
        raise _error(408, "generation_body_timeout", "The request body timed out.") from None
    except ClientDisconnect:
        raise _error(
            400, "generation_body_incomplete", "The request body was incomplete."
        ) from None
    except ValidationError:
        raise _error(
            422,
            "generation_invalid_prompt",
            "Provide a non-blank prompt of at most 8,000 characters and no other fields.",
        ) from None


@router.post(
    "/generate",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": GenerationRequest.model_json_schema()}},
        },
    },
)
async def generate(request: Request, response: Response, owner: OwnerMutation) -> GenerationResult:
    service = cast(LLMService | None, request.app.state.llm)
    try:
        if service is None:
            raise GenerationError(FailureCode.DISABLED)
        prompt = await _read_prompt(request)
        result = await service.generate(owner.scope.user_id, prompt)
    except GenerationError as error:
        status, code, message = FAILURES[error.code]
        raise _error(status, code, message, retry_after=error.retry_after) from None
    response.headers.update(PRIVATE)
    return result
