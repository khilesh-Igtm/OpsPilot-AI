import asyncio
from typing import cast

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import ValidationError
from starlette.requests import ClientDisconnect

from app.api.authentication import PRIVATE
from app.api.authorization import OwnerMutation
from app.schemas.gemini import FailureCode, GenerationError, GenerationRequest, GenerationResult
from app.services.gemini import GeminiService

router = APIRouter(prefix="/api/v1/llm", tags=["generation"])
MAX_BODY_BYTES = 64 * 1024
FAILURES: dict[FailureCode, tuple[int, str]] = {
    FailureCode.DISABLED: (503, "Text generation is not configured."),
    FailureCode.CREDENTIALS: (503, "Text generation credentials are unavailable."),
    FailureCode.MODEL: (503, "The configured model is unavailable."),
    FailureCode.QUOTA: (429, "The text generation provider quota is exhausted."),
    FailureCode.TIMEOUT: (504, "Text generation timed out."),
    FailureCode.BLOCKED: (422, "The provider blocked this generation."),
    FailureCode.EMPTY: (502, "The provider returned no text."),
    FailureCode.MALFORMED: (502, "The provider returned an unexpected response."),
    FailureCode.REJECTED: (502, "The provider rejected the generation request."),
    FailureCode.UNAVAILABLE: (503, "Text generation is temporarily unavailable."),
    FailureCode.RATE_LIMIT: (429, "Too many generation requests. Try again later."),
    FailureCode.BUSY: (503, "Text generation is at capacity. Try again shortly."),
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
    service = cast(GeminiService | None, request.app.state.gemini)
    try:
        if service is None:
            raise GenerationError(FailureCode.DISABLED)
        prompt = await _read_prompt(request)
        result = await service.generate(owner.scope.user_id, prompt)
    except GenerationError as error:
        status, message = FAILURES[error.code]
        raise _error(status, error.code, message, retry_after=error.retry_after) from None
    response.headers.update(PRIVATE)
    return result
