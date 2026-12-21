import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from time import perf_counter

from fastapi import HTTPException, Request
from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import ClientDisconnect

from app.adapters.google_workspace import WorkspaceError
from app.adapters.workspace_mcp import WorkspaceReadError
from app.api.authentication import PRIVATE
from app.schemas.llm import FailureCode, GenerationError

MAX_BODY_BYTES = 1024


def workspace_timing(started: float) -> str:
    return f"workspace;dur={(perf_counter() - started) * 1000:.1f}"


def read_error(status: int, code: str, retry_after: int = 0) -> HTTPException:
    headers = {**PRIVATE}
    if retry_after:
        headers["Retry-After"] = str(retry_after)
    return HTTPException(status, detail={"code": code}, headers=headers)


async def read_command[Model: BaseModel](
    request: Request, model: type[Model], *, limit: int = MAX_BODY_BYTES
) -> Model:
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise read_error(415, "invalid_media_type")
    body = bytearray()
    try:
        async with asyncio.timeout(2):
            async for chunk in request.stream():
                if len(body) + len(chunk) > limit:
                    raise read_error(413, "body_too_large")
                body.extend(chunk)
        return model.model_validate_json(body)
    except TimeoutError:
        raise read_error(408, "body_timeout") from None
    except (ValidationError, ClientDisconnect):
        raise read_error(422, "invalid_command") from None


@contextmanager
def workspace_read_errors() -> Iterator[None]:
    try:
        yield
    except (WorkspaceError, WorkspaceReadError) as error:
        status = {
            "insufficient": 403,
            "calendar_availability_required": 403,
            "gmail_read_required": 403,
            "ambiguous_time": 422,
            "calendar_unavailable": 503,
            "forbidden": 403,
            "not_found": 404,
            "busy": 409,
            "reconnect": 409,
            "rate_limited": 429,
            "timeout": 504,
            "unavailable": 503,
        }.get(error.code, 502)
        raise read_error(
            status, error.code, error.retry_after if isinstance(error, WorkspaceReadError) else 0
        ) from None
    except GenerationError as error:
        if error.code in {FailureCode.TOOL_TIMEOUT, FailureCode.TIMEOUT}:
            raise read_error(504, "timeout") from None
        if error.code is FailureCode.RATE_LIMIT:
            raise read_error(429, "rate_limited", error.retry_after) from None
        raise read_error(503, "unavailable", error.retry_after) from None
    except (SQLAlchemyError, TimeoutError):
        raise read_error(503, "unavailable") from None
