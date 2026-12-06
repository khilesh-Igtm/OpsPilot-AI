from collections.abc import Iterator
from contextlib import contextmanager
from typing import cast

from fastapi import APIRouter, Request, Response
from sqlalchemy.exc import SQLAlchemyError

from app.api.authentication import PRIVATE, settings_for
from app.api.authorization import CurrentOwner, OwnerMutation, parse_resource_id
from app.api.llm import FAILURES, REQUEST_SCHEMA, _error, _read_prompt
from app.repositories.runs import RunError
from app.schemas.llm import FailureCode, GenerationError
from app.services.llm import LLMService
from app.services.runs import RunService, RunView

router = APIRouter(prefix="/api/v1/llm/runs", tags=["generation"])
RUN_ERRORS = {
    "run_not_found": (404, "Run not found."),
    "run_busy": (409, "The run is currently claimed."),
    "run_terminal": (409, "The run has already ended."),
    "run_incompatible": (409, "The run is incompatible with this deployment."),
    "run_capacity": (429, "The account has reached its run storage limit."),
    "run_checkpoint_unavailable": (503, "The run checkpoint is unavailable."),
}


@contextmanager
def _runs(request: Request, response: Response) -> Iterator[RunService]:
    service = cast(RunService | None, request.app.state.runs)
    if service is None:
        raise _error(503, "runs_disabled", "Persistent runs are unavailable.")
    try:
        yield service
    except RunError as error:
        status, message = RUN_ERRORS[error.code]
        raise _error(status, error.code, message) from None
    except GenerationError as error:
        status, code, message = FAILURES[error.code]
        raise _error(status, code, message, retry_after=error.retry_after) from None
    except (SQLAlchemyError, TimeoutError):
        raise _error(503, "run_storage_unavailable", "Run storage is unavailable.") from None
    response.headers.update(PRIVATE)


def _llm(request: Request) -> LLMService:
    service = cast(LLMService | None, request.app.state.llm)
    if service is None:
        raise GenerationError(FailureCode.DISABLED)
    return service


@router.post("", status_code=201, openapi_extra=REQUEST_SCHEMA)
async def create_run(request: Request, response: Response, owner: OwnerMutation) -> RunView:
    with _runs(request, response) as runs:
        return await runs.create(owner.scope, await _read_prompt(request), _llm(request).mode)


@router.get("/{run_id}")
async def read_run(
    run_id: str,
    request: Request,
    response: Response,
    owner: CurrentOwner,
) -> RunView:
    with _runs(request, response) as runs:
        return await runs.read(owner.scope, parse_resource_id(run_id, "Run"))


@router.post("/{run_id}/resume")
async def resume_run(
    run_id: str,
    request: Request,
    response: Response,
    owner: OwnerMutation,
) -> RunView:
    with _runs(request, response) as runs:
        return await runs.resume(
            owner.scope,
            parse_resource_id(run_id, "Run"),
            _llm(request),
            settings_for(request).gemini_timeout_seconds,
        )


@router.delete("/{run_id}", status_code=204)
async def delete_run(
    run_id: str,
    request: Request,
    response: Response,
    owner: OwnerMutation,
) -> None:
    with _runs(request, response) as runs:
        await runs.remove(owner.scope, parse_resource_id(run_id, "Run"))
