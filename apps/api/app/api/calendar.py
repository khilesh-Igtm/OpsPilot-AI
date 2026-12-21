from time import perf_counter
from typing import cast

from fastapi import APIRouter, Request, Response

from app.api.authentication import PRIVATE
from app.api.authorization import OwnerMutation
from app.api.workspace_read import read_command, read_error, workspace_read_errors, workspace_timing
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
    with workspace_read_errors():
        result = await service.run(owner.scope, owner.principal.user.email, command)
    response.headers.update(PRIVATE)
    response.headers["Server-Timing"] = workspace_timing(started)
    return result
