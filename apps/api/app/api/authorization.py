from dataclasses import dataclass
from hmac import compare_digest
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request

from app.api.authentication import PRIVATE, Authenticated, CurrentUser, settings_for
from app.db.ownership import OwnerScope
from app.services.auth import csrf_token


@dataclass(frozen=True, slots=True)
class AuthorizedOwner:
    principal: Authenticated
    scope: OwnerScope


def current_owner(authenticated: CurrentUser) -> AuthorizedOwner:
    return AuthorizedOwner(authenticated, OwnerScope(authenticated.user.id))


CurrentOwner = Annotated[AuthorizedOwner, Depends(current_owner)]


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


def require_owner_mutation(request: Request, owner: CurrentOwner) -> AuthorizedOwner:
    require_origin(request)
    if not has_csrf_proof(request, owner.principal.token):
        raise invalid_csrf()
    return owner


OwnerMutation = Annotated[AuthorizedOwner, Depends(require_owner_mutation)]


def resource_not_found(resource: str) -> HTTPException:
    return HTTPException(404, f"{resource} not found", headers=PRIVATE)


def parse_resource_id(value: str, resource: str) -> UUID:
    try:
        target = UUID(value)
    except ValueError:
        raise resource_not_found(resource) from None
    if str(target) != value.lower():
        raise resource_not_found(resource)
    return target
