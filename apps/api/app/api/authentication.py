from dataclasses import dataclass, field
from typing import Annotated, cast

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy.exc import SQLAlchemyError

from app.adapters.google_oidc import GoogleOIDC
from app.core.settings import Settings
from app.db.database import get_database
from app.models import LoginSession, User
from app.services.auth import AuthService, valid_token

PRIVATE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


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
