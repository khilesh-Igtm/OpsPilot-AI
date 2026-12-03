from dataclasses import dataclass, field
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
from app.models import User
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


@dataclass(frozen=True, slots=True)
class Authenticated:
    user: User
    token: str = field(repr=False)


def settings_for(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def auth_service(request: Request) -> AuthService:
    provider = cast(GoogleOIDC | None, request.app.state.google)
    database = get_database(request)
    if provider is None or database is None:
        raise unavailable()
    return AuthService(database, provider)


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
        user = await auth_service(request).current_user(token)
    except SQLAlchemyError:
        raise unavailable() from None
    if user is None:
        raise unauthorized()
    return Authenticated(user, token)


CurrentUser = Annotated[Authenticated, Depends(current_user)]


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
async def me(authenticated: CurrentUser, response: Response) -> SessionView:
    response.headers.update(PRIVATE)
    user = authenticated.user
    return SessionView(
        user=PublicUser(id=user.id, email=user.email, display_name=user.display_name),
        csrf_token=csrf_token(authenticated.token),
    )


@router.post("/logout", status_code=204)
async def logout(request: Request) -> Response:
    settings = settings_for(request)
    if request.headers.get("origin") != settings.frontend_url:
        raise HTTPException(403, "Forbidden origin", headers=PRIVATE)

    token = request.cookies.get(cookie_name(settings, "session"), "")
    if valid_token(token):
        try:
            service = auth_service(request)
            supplied = request.headers.get("x-csrf-token", "")
            if not compare_digest(supplied.encode(), csrf_token(token).encode()):
                if await service.current_user(token) is not None:
                    raise HTTPException(403, "Invalid CSRF token", headers=PRIVATE)
            else:
                await service.logout(token)
        except SQLAlchemyError:
            raise unavailable() from None
    response = Response(status_code=204, headers=PRIVATE)
    clear_cookie(response, settings, "session")
    return response
