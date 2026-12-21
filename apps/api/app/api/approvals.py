from collections.abc import Iterator
from contextlib import contextmanager
from typing import cast

from fastapi import APIRouter, Request, Response

from app.api.authentication import PRIVATE, settings_for
from app.api.authorization import CurrentOwner, OwnerMutation, parse_resource_id
from app.api.workspace_read import read_command, read_error, workspace_read_errors
from app.repositories.approvals import ApprovalError
from app.repositories.runs import RunError
from app.schemas.approvals import ApprovalDecision, ApprovalView, NewApprovals
from app.services.approvals import ApprovalService, DispatchSession

router = APIRouter(prefix="/api/v1/approvals", tags=["approvals"])
BODY_LIMIT = 32768


def _available(request: Request) -> ApprovalService:
    service = cast(ApprovalService | None, getattr(request.app.state, "approvals", None))
    if service is None:
        raise read_error(503, "approvals_disabled")
    return service


@contextmanager
def _errors() -> Iterator[None]:
    with workspace_read_errors():
        try:
            yield
        except ApprovalError as error:
            status = {
                "not_found": 404,
                "approval_changed": 409,
                "grant_changed": 409,
                "invalid_payload": 409,
                "event_changed": 409,
                "provider_rejected": 422,
                "invalid_edit": 422,
                "unsupported_event": 422,
                "unsupported_target": 422,
                "test_recipient_required": 403,
                "notifications_required": 422,
                "reply_changed": 409,
                "too_many_approvals": 429,
                "rate_limited": 429,
                "forbidden": 403,
                "reconnect": 409,
            }.get(error.code, 503)
            raise read_error(status, error.code) from None
        except RunError:
            raise read_error(503, "unavailable") from None


@router.get("")
async def list_approvals(
    request: Request, response: Response, owner: CurrentOwner
) -> list[ApprovalView]:
    response.headers.update(PRIVATE)
    with _errors():
        return await _available(request).list_owned(owner.scope, owner.principal.user.email)


@router.post("")
async def create_approvals(
    request: Request, response: Response, owner: OwnerMutation
) -> list[ApprovalView]:
    response.headers.update(PRIVATE)
    command = await read_command(request, NewApprovals, limit=BODY_LIMIT)
    with _errors():
        return await _available(request).create(
            owner.scope, owner.principal.user.email, command.actions
        )


@router.post("/{approval_id}/decision")
async def decide_approval(
    request: Request, response: Response, approval_id: str, owner: OwnerMutation
) -> ApprovalView:
    response.headers.update(PRIVATE)
    target = parse_resource_id(approval_id, "Approval")
    command = await read_command(request, ApprovalDecision, limit=BODY_LIMIT)
    with _errors():
        return await _available(request).decide(
            owner.scope,
            owner.principal.user.email,
            target,
            command,
            session=DispatchSession(
                owner.principal.session.id, settings_for(request).session_idle_timeout_seconds
            ),
        )
