from time import perf_counter
from typing import cast

from fastapi import APIRouter, Request, Response

from app.api.authentication import PRIVATE
from app.api.authorization import OwnerMutation
from app.api.workspace_read import read_command, read_error, workspace_read_errors, workspace_timing
from app.db.database import get_database
from app.repositories.activity import record_workspace
from app.services.calendar import CalendarRequest, CalendarResult, CalendarService

router = APIRouter(prefix="/api/v1/calendar", tags=["calendar"])


@router.post(
    "/workflows",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": CalendarRequest.model_json_schema()}},
        }
    },
)
async def workflow(request: Request, response: Response, owner: OwnerMutation) -> CalendarResult:
    service = cast(CalendarService | None, request.app.state.calendar)
    if service is None:
        raise read_error(503, "calendar_disabled")
    command = await read_command(request, CalendarRequest)
    started = perf_counter()
    async with record_workspace(
        get_database(request), owner.scope, f"calendar_{command.action}"
    ) as operations:
        with workspace_read_errors():
            result = await service.run(
                owner.scope, owner.principal.user.email, command, operations=operations
            )
    response.headers.update(PRIVATE)
    response.headers["Server-Timing"] = workspace_timing(started)
    return result
