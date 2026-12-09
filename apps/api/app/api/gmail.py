import asyncio
from typing import cast

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import ClientDisconnect

from app.adapters.gmail import GmailError
from app.adapters.google_workspace import WorkspaceError
from app.api.authentication import PRIVATE
from app.api.authorization import OwnerMutation
from app.schemas.llm import FailureCode, GenerationError
from app.services.gmail import GmailRequest, GmailResult, GmailService

router = APIRouter(prefix="/api/v1/gmail", tags=["gmail"])
MAX_BODY_BYTES = 1024


def _error(status: int, code: str, retry_after: int = 0) -> HTTPException:
    headers = {**PRIVATE}
    if retry_after:
        headers["Retry-After"] = str(retry_after)
    return HTTPException(status, detail={"code": code}, headers=headers)


async def _read_command(request: Request) -> GmailRequest:
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise _error(415, "invalid_media_type")
    body = bytearray()
    try:
        async with asyncio.timeout(2):
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_BODY_BYTES:
                    raise _error(413, "body_too_large")
                body.extend(chunk)
        return GmailRequest.model_validate_json(body)
    except TimeoutError:
        raise _error(408, "body_timeout") from None
    except (ValidationError, ClientDisconnect):
        raise _error(422, "invalid_command") from None


@router.post(
    "/workflows",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": GmailRequest.model_json_schema()}},
        }
    },
)
async def workflow(request: Request, response: Response, owner: OwnerMutation) -> GmailResult:
    service = cast(GmailService | None, request.app.state.gmail)
    if service is None:
        raise _error(503, "gmail_disabled")
    command = await _read_command(request)
    try:
        result = await service.run(owner.scope, owner.principal.user.email, command)
    except (WorkspaceError, GmailError) as error:
        status = {
            "insufficient": 403,
            "forbidden": 403,
            "not_found": 404,
            "busy": 409,
            "reconnect": 409,
            "rate_limited": 429,
            "timeout": 504,
            "unavailable": 503,
        }.get(error.code, 502)
        raise _error(
            status, error.code, error.retry_after if isinstance(error, GmailError) else 0
        ) from None
    except GenerationError as error:
        if error.code in {FailureCode.TOOL_TIMEOUT, FailureCode.TIMEOUT}:
            raise _error(504, "timeout") from None
        if error.code is FailureCode.RATE_LIMIT:
            raise _error(429, "rate_limited", error.retry_after) from None
        raise _error(503, "unavailable", error.retry_after) from None
    except (SQLAlchemyError, TimeoutError):
        raise _error(503, "unavailable") from None
    response.headers.update(PRIVATE)
    return result
