from time import perf_counter
from typing import cast

from fastapi import APIRouter, Request, Response

from app.api.authentication import PRIVATE
from app.api.authorization import OwnerMutation
from app.api.workspace_read import read_command, read_error, workspace_read_errors, workspace_timing
from app.db.database import get_database
from app.repositories.activity import record_workspace
from app.services.gmail import GmailRequest, GmailResult, GmailService

router = APIRouter(prefix="/api/v1/gmail", tags=["gmail"])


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
        raise read_error(503, "gmail_disabled")
    command = await read_command(request, GmailRequest)
    started = perf_counter()
    async with record_workspace(
        get_database(request), owner.scope, f"gmail_{command.action}"
    ) as operations:
        with workspace_read_errors():
            result = await service.run(
                owner.scope, owner.principal.user.email, command, operations=operations
            )
    response.headers.update(PRIVATE)
    response.headers["Server-Timing"] = workspace_timing(started)
    return result
