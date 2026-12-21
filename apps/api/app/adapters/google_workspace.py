from asyncio import timeout
from base64 import urlsafe_b64encode
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Literal, Protocol
from urllib.parse import urlencode

import httpx2
from joserfc.errors import JoseError
from joserfc.jwk import KeySet
from pydantic import BaseModel, Field, SecretStr

from app.adapters.google_oidc import InvalidIdentity, verify_subject

type Capability = Literal[
    "gmail", "calendar", "gmail_readonly", "calendar_events", "gmail_send", "calendar_write"
]
SCOPES: dict[Capability, str] = {
    "gmail": "https://www.googleapis.com/auth/gmail.metadata",
    "gmail_readonly": "https://www.googleapis.com/auth/gmail.readonly",
    "calendar": "https://www.googleapis.com/auth/calendar.freebusy",
    "calendar_events": "https://www.googleapis.com/auth/calendar.events.readonly",
    "gmail_send": "https://www.googleapis.com/auth/gmail.send",
    "calendar_write": "https://www.googleapis.com/auth/calendar.events.owned",
}
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
KEYS_URL = "https://www.googleapis.com/oauth2/v3/certs"


class WorkspaceError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class TokenSet:
    access: SecretStr
    refresh: SecretStr | None
    expires_in: int
    scopes: frozenset[str] | None


@dataclass(frozen=True, slots=True)
class WorkspaceAuthorization:
    subject: str
    tokens: TokenSet = field(repr=False)


class WorkspaceProvider(Protocol):
    def authorization_url(
        self, state: str, nonce: str, verifier: str, capability: Capability
    ) -> str: ...

    async def exchange(
        self,
        code: str,
        nonce: str,
        verifier: str,
    ) -> WorkspaceAuthorization: ...

    async def refresh(self, refresh_token: SecretStr) -> TokenSet: ...

    async def revoke(self, refresh_token: SecretStr) -> None: ...


class TokenResponse(BaseModel):
    access_token: SecretStr
    refresh_token: SecretStr | None = None
    token_type: str
    expires_in: int = Field(gt=0, le=86400)
    scope: str | None = Field(default=None, max_length=4096)
    id_token: SecretStr | None = None

    def tokens(self) -> TokenSet:
        for token in (self.access_token, self.refresh_token):
            if token is not None:
                value = token.get_secret_value()
                if not 0 < len(value) <= 8192 or any(not 33 <= ord(c) <= 126 for c in value):
                    raise WorkspaceError("unavailable")
        if self.token_type.casefold() != "bearer":
            raise WorkspaceError("unavailable")
        scopes = frozenset(self.scope.split()) if self.scope is not None else None
        return TokenSet(self.access_token, self.refresh_token, self.expires_in, scopes)


class GoogleWorkspace:
    def __init__(
        self,
        client_id: str,
        client_secret: SecretStr,
        redirect_uri: str,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._client_id = client_id
        self._secret = client_secret
        self._redirect = redirect_uri
        self._transport = transport

    def authorization_url(
        self, state: str, nonce: str, verifier: str, capability: Capability
    ) -> str:
        challenge = urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip("=")
        return (
            AUTH_URL
            + "?"
            + urlencode(
                {
                    "client_id": self._client_id,
                    "redirect_uri": self._redirect,
                    "response_type": "code",
                    "scope": f"openid {SCOPES[capability]}",
                    "state": state,
                    "nonce": nonce,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "include_granted_scopes": "true",
                    "access_type": "offline",
                    "prompt": "consent select_account",
                }
            )
        )

    def _client(self) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(
            transport=self._transport, timeout=4, trust_env=False, follow_redirects=False
        )

    async def _token(self, client: httpx2.AsyncClient, data: dict[str, str]) -> TokenResponse:
        response = await client.post(
            TOKEN_URL,
            data={
                **data,
                "client_id": self._client_id,
                "client_secret": self._secret.get_secret_value(),
            },
        )
        if response.status_code == 400:
            error = response.json()
            if isinstance(error, dict) and error.get("error") == "invalid_grant":
                raise WorkspaceError("reconnect")
        response.raise_for_status()
        return TokenResponse.model_validate_json(response.content, strict=True)

    async def exchange(self, code: str, nonce: str, verifier: str) -> WorkspaceAuthorization:
        try:
            async with timeout(8), self._client() as client:
                result = await self._token(
                    client,
                    {
                        "code": code,
                        "code_verifier": verifier,
                        "redirect_uri": self._redirect,
                        "grant_type": "authorization_code",
                    },
                )
                if result.id_token is None or len(result.id_token.get_secret_value()) > 16384:
                    raise WorkspaceError("invalid")
                response = await client.get(KEYS_URL)
                response.raise_for_status()
                subject = verify_subject(
                    result.id_token.get_secret_value(),
                    KeySet.import_key_set(response.json()),
                    self._client_id,
                    nonce,
                )
                return WorkspaceAuthorization(subject, result.tokens())
        except InvalidIdentity:
            raise WorkspaceError("invalid") from None
        except (httpx2.HTTPError, TimeoutError, ValueError, TypeError, KeyError, JoseError):
            raise WorkspaceError("unavailable") from None

    async def refresh(self, refresh_token: SecretStr) -> TokenSet:
        try:
            async with timeout(8), self._client() as client:
                result = await self._token(
                    client,
                    {
                        "refresh_token": refresh_token.get_secret_value(),
                        "grant_type": "refresh_token",
                    },
                )
                return result.tokens()
        except (httpx2.HTTPError, TimeoutError, ValueError, TypeError, KeyError):
            raise WorkspaceError("unavailable") from None

    async def revoke(self, refresh_token: SecretStr) -> None:
        try:
            async with timeout(8), self._client() as client:
                response = await client.post(
                    REVOKE_URL, data={"token": refresh_token.get_secret_value()}
                )
                if response.status_code == 400:
                    error = response.json()
                    if isinstance(error, dict) and error.get("error") == "invalid_token":
                        return
                response.raise_for_status()
        except (httpx2.HTTPError, TimeoutError, ValueError, TypeError):
            raise WorkspaceError("unavailable") from None
