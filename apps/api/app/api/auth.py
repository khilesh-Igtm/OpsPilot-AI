from dataclasses import dataclass, field
from datetime import datetime
from hmac import compare_digest
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from app.adapters.google_oidc import (
    GOOGLE_ISSUERS,
    GoogleOIDC,
    InvalidIdentity,
    ProviderUnavailable,
)
from app.core.settings import Settings
from app.db.database import get_database
from app.models import LoginSession, User
from app.services.auth import FLOW_TTL_SECONDS, AuthService, csrf_token, valid_token

router = APIRouter(prefix="/api/auth")
PRIVATE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


class PublicUser(BaseModel):
    id: UUID
    email: str
    display_name: str | None


class SessionView(BaseModel):
    user: PublicUser
    csrf_token: str


class PublicSession(BaseModel):
    id: UUID
    created_at: datetime
    last_activity_at: datetime
    expires_at: datetime
    current: bool


@dataclass(frozen=True, slots=True)
class Authenticated:
    user: User
    session: LoginSession = field(repr=False)
    token: str = field(repr=False)


def settings_for(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def auth_service(request: Request) -> AuthService:
    provider = cast(GoogleOIDC | None, request.app.state.google)
    database = get_database(request)
    if provider is None or database is None:
        raise unavailable()
    return AuthService(database, provider, settings_for(request))


def unavailable() -> HTTPException:
    return HTTPException(503, "Authentication unavailable", headers=PRIVATE)


def unauthorized() -> HTTPException:
    return HTTPException(401, "Sign in required", headers=PRIVATE)


def cookie_name(settings: Settings, purpose: str) -> str:
    prefix = "__Host-" if settings.session_cookie_secure else ""
    return f"{prefix}opspilot_{purpose}"


def clear_cookie(response: Response, settings: Settings, purpose: str) -> None:
    response.delete_cookie(
        cookie_name(settings, purpose),
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite="lax",
    )


def redirect(settings: Settings, path: str) -> RedirectResponse:
    return RedirectResponse(settings.frontend_url + path, status_code=303, headers=PRIVATE)


async def current_user(request: Request) -> Authenticated:
    settings = settings_for(request)
    token = request.cookies.get(cookie_name(settings, "session"), "")
    if not valid_token(token):
        raise unauthorized()
    try:
        identity = await auth_service(request).current_user(token)
    except SQLAlchemyError:
        raise unavailable() from None
    if identity is None:
        raise unauthorized()
    user, session = identity
    return Authenticated(user, session, token)


CurrentUser = Annotated[Authenticated, Depends(current_user)]


def require_origin(request: Request) -> None:
    if request.headers.getlist("origin") != [settings_for(request).frontend_url]:
        raise HTTPException(403, "Forbidden origin", headers=PRIVATE)


def has_csrf_proof(request: Request, token: str) -> bool:
    proofs = request.headers.getlist("x-csrf-token")
    return (
        len(proofs) == 1
        and len(proofs[0]) == 64
        and compare_digest(proofs[0].encode(), csrf_token(token).encode())
    )


def invalid_csrf() -> HTTPException:
    return HTTPException(403, "Invalid CSRF token", headers=PRIVATE)


def session_mutation(request: Request, authenticated: CurrentUser) -> Authenticated:
    require_origin(request)
    if not has_csrf_proof(request, authenticated.token):
        raise invalid_csrf()
    return authenticated


SessionMutation = Annotated[Authenticated, Depends(session_mutation)]


def cleared_session_response(request: Request) -> Response:
    response = Response(status_code=204, headers=PRIVATE)
    clear_cookie(response, settings_for(request), "session")
    return response


@router.get("/google/login")
async def login(request: Request) -> RedirectResponse:
    settings = settings_for(request)
    try:
        started = await auth_service(request).start()
    except (ProviderUnavailable, SQLAlchemyError, HTTPException):
        return redirect(settings, "/?auth=unavailable")

    response = RedirectResponse(started.url, status_code=303, headers=PRIVATE)
    response.set_cookie(
        cookie_name(settings, "oauth"),
        started.browser,
        max_age=FLOW_TTL_SECONDS,
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite="lax",
    )
    return response


@router.get("/google/callback")
async def callback(request: Request) -> RedirectResponse:
    settings = settings_for(request)
    query = request.query_params
    browser = request.cookies.get(cookie_name(settings, "oauth"), "")
    state = query.get("state", "")
    if any(len(query.getlist(field)) > 1 for field in ("state", "code", "error", "iss")):
        return redirect(settings, "/?auth=invalid")
    if not valid_token(browser) or not valid_token(state):
        return redirect(settings, "/?auth=invalid")
    try:
        service = auth_service(request)
        flow = await service.consume(state, browser)
    except (SQLAlchemyError, HTTPException):
        return redirect(settings, "/?auth=unavailable")
    if flow is None:
        return redirect(settings, "/?auth=invalid")

    code = query.get("code", "")
    error = query.get("error")
    issuer = query.get("iss")
    if error == "access_denied" and not code and issuer in (None, *GOOGLE_ISSUERS):
        response = redirect(settings, "/?auth=denied")
    elif error is not None or not 0 < len(code) <= 4096 or issuer not in (None, *GOOGLE_ISSUERS):
        response = redirect(settings, "/?auth=invalid")
    else:
        previous = request.cookies.get(cookie_name(settings, "session"), "")
        try:
            issued = await service.finish(flow, code, previous, settings.session_ttl_seconds)
        except (ProviderUnavailable, SQLAlchemyError):
            response = redirect(settings, "/?auth=unavailable")
        except InvalidIdentity:
            response = redirect(settings, "/?auth=invalid")
        else:
            response = redirect(settings, "/account")
            response.set_cookie(
                cookie_name(settings, "session"),
                issued.token,
                max_age=settings.session_ttl_seconds,
                expires=issued.expires_at,
                secure=settings.session_cookie_secure,
                httponly=True,
                samesite="lax",
            )
    clear_cookie(response, settings, "oauth")
    return response


@router.get("/me")
async def me(request: Request, authenticated: CurrentUser, response: Response) -> SessionView:
    response.headers.update(PRIVATE)
    response.headers["X-Session-Activity-Interval"] = str(
        min(60, settings_for(request).session_activity_interval_seconds)
    )
    user = authenticated.user
    return SessionView(
        user=PublicUser(id=user.id, email=user.email, display_name=user.display_name),
        csrf_token=csrf_token(authenticated.token),
    )


@router.post("/logout", status_code=204)
async def logout(request: Request) -> Response:
    settings = settings_for(request)
    require_origin(request)

    token = request.cookies.get(cookie_name(settings, "session"), "")
    if valid_token(token):
        try:
            service = auth_service(request)
            if not has_csrf_proof(request, token):
                if await service.current_user(token) is not None:
                    raise invalid_csrf()
            else:
                await service.logout(token)
        except SQLAlchemyError:
            raise unavailable() from None
    return cleared_session_response(request)


@router.get("/sessions")
async def sessions(
    request: Request, response: Response, authenticated: CurrentUser
) -> list[PublicSession]:
    response.headers.update(PRIVATE)
    try:
        rows = await auth_service(request).list_sessions(authenticated.user.id)
    except SQLAlchemyError:
        raise unavailable() from None
    return [
        PublicSession(
            id=row.id,
            created_at=row.created_at,
            last_activity_at=row.last_activity_at,
            expires_at=row.expires_at,
            current=row.id == authenticated.session.id,
        )
        for row in rows
    ]


@router.delete("/sessions/{session_id}", status_code=204)
async def revoke_session(
    request: Request, session_id: str, authenticated: SessionMutation
) -> Response:
    try:
        target = UUID(session_id)
    except ValueError:
        raise HTTPException(404, "Session not found", headers=PRIVATE) from None
    try:
        found = await auth_service(request).revoke_session(authenticated.user.id, target)
    except SQLAlchemyError:
        raise unavailable() from None
    if not found:
        raise HTTPException(404, "Session not found", headers=PRIVATE)
    if target == authenticated.session.id:
        return cleared_session_response(request)
    return Response(status_code=204, headers=PRIVATE)


@router.post("/logout-all", status_code=204)
async def logout_all(request: Request, authenticated: SessionMutation) -> Response:
    try:
        revoked = await auth_service(request).logout_all(authenticated.user.id, authenticated.token)
    except SQLAlchemyError:
        raise unavailable() from None
    if not revoked:
        raise unauthorized()
    return cleared_session_response(request)


@router.post("/activity", status_code=204)
async def activity(request: Request, authenticated: SessionMutation) -> Response:
    try:
        await auth_service(request).record_activity(authenticated.session)
    except SQLAlchemyError:
        raise unavailable() from None
    return Response(status_code=204, headers=PRIVATE)
