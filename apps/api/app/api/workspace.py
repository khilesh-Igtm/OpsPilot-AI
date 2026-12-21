from typing import cast

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from app.adapters.google_oidc import GOOGLE_ISSUERS
from app.adapters.google_workspace import Capability, WorkspaceError
from app.api.auth import redirect
from app.api.authentication import PRIVATE, current_user, settings_for
from app.api.authorization import CurrentOwner, OwnerMutation, current_owner
from app.services.approvals import live_allowed
from app.services.auth import valid_token
from app.services.workspace import WorkspaceService, WorkspaceStatus

router = APIRouter(prefix="/api/connections/google", tags=["workspace"])


class AuthorizeURL(BaseModel):
    url: str


def capability_enabled(request: Request, capability: str, email: str) -> bool:
    settings = settings_for(request)
    if capability == "gmail_readonly":
        return settings.gmail_agent_enabled
    if capability == "calendar_events":
        return settings.calendar_agent_enabled
    if capability in {"gmail_send", "calendar_write"}:
        return (
            settings.approvals_enabled
            and settings.auth_local_development
            and not settings.demo_mode
            and settings.checkpoint_key is not None
            and live_allowed(
                email, settings.approvals_live_email, settings.approvals_live_recipient
            )
        )
    return True


def workspace(request: Request) -> WorkspaceService | None:
    return cast(WorkspaceService | None, request.app.state.workspace)


def failure(code: str) -> HTTPException:
    status = {"busy": 409, "insufficient": 403, "reconnect": 409}.get(code, 503)
    return HTTPException(status, detail={"code": code}, headers=PRIVATE)


@router.get("")
async def status(request: Request, response: Response, owner: CurrentOwner) -> WorkspaceStatus:
    response.headers.update(PRIVATE)
    service = workspace(request)
    try:
        if service is None:
            return WorkspaceStatus(status="unconfigured")
        connection = await service.status(owner.scope)
        connection.gmail_agent_enabled = settings_for(request).gmail_agent_enabled
        connection.calendar_agent_enabled = settings_for(request).calendar_agent_enabled
        connection.approvals_enabled = capability_enabled(
            request, "gmail_send", owner.principal.user.email
        )
        return connection
    except WorkspaceError as error:
        raise failure(error.code) from None
    except (SQLAlchemyError, TimeoutError):
        raise failure("unavailable") from None


@router.post("/authorize/{capability}")
async def authorize(
    capability: Capability,
    request: Request,
    response: Response,
    owner: OwnerMutation,
) -> AuthorizeURL:
    service = workspace(request)
    if service is None or not capability_enabled(request, capability, owner.principal.user.email):
        raise failure("unavailable")
    try:
        url = await service.start(owner.scope, owner.principal.session.id, capability)
    except WorkspaceError as error:
        raise failure(error.code) from None
    except (SQLAlchemyError, TimeoutError):
        raise failure("unavailable") from None
    response.headers.update(PRIVATE)
    return AuthorizeURL(url=url)


@router.get("/callback")
async def callback(request: Request) -> RedirectResponse:
    settings = settings_for(request)
    query = request.query_params
    state = query.get("state")
    service = workspace(request)
    if service is None:
        return redirect(settings, "/account?workspace=unavailable")
    if (
        state is None
        or not valid_token(state)
        or any(len(query.getlist(name)) > 1 for name in ("state", "code", "error", "iss"))
        or query.get("iss") not in (None, *GOOGLE_ISSUERS)
    ):
        return redirect(settings, "/account?workspace=invalid")
    try:
        owner = current_owner(await current_user(request))
        flow = await service.consume(owner.scope, owner.principal.session.id, state)
        code, denied = query.get("code", ""), query.get("error")
        if not capability_enabled(request, flow.capability, owner.principal.user.email):
            outcome = "unavailable"
        elif denied == "access_denied" and not code:
            outcome = "denied"
        elif denied is not None or not 0 < len(code) <= 4096:
            outcome = "invalid"
        else:
            await service.finish(owner.scope, flow, code, owner.principal.user.google_sub)
            outcome = "connected"
    except WorkspaceError as error:
        outcome = (
            error.code
            if error.code
            in {
                "invalid",
                "busy",
                "insufficient",
                "account_mismatch",
                "reconnect",
            }
            else "unavailable"
        )
    except HTTPException as error:
        outcome = "invalid" if error.status_code == 401 else "unavailable"
    except (SQLAlchemyError, TimeoutError):
        outcome = "unavailable"
    return redirect(settings, "/account?workspace=" + outcome)


@router.delete("", status_code=204)
async def disconnect(request: Request, owner: OwnerMutation) -> Response:
    service = workspace(request)
    if service is None:
        raise failure("unavailable")
    try:
        await service.disconnect(owner.scope)
    except WorkspaceError as error:
        raise failure(error.code) from None
    except (SQLAlchemyError, TimeoutError):
        raise failure("unavailable") from None
    return Response(status_code=204, headers=PRIVATE)
