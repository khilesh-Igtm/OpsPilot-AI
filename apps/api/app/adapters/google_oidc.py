from asyncio import timeout
from dataclasses import dataclass
from hmac import compare_digest
from time import time
from typing import Annotated

import httpx2
from authlib.integrations.base_client.errors import OAuthError
from authlib.integrations.httpx_client import AsyncOAuth2Client
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet
from pydantic import BaseModel, Field, StringConstraints

from app.repositories.users import UserProfile

ISSUER = "https://accounts.google.com"
DISCOVERY = f"{ISSUER}/.well-known/openid-configuration"
GOOGLE_ISSUERS = (ISSUER, "accounts.google.com")
DEADLINE = 8


class ProviderUnavailable(Exception):
    pass


class InvalidIdentity(Exception):
    pass


@dataclass(frozen=True, slots=True)
class GoogleIdentity:
    subject: str
    profile: UserProfile


class Discovery(BaseModel):
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str


class GoogleSubjectClaims(BaseModel):
    iss: str
    sub: Annotated[str, StringConstraints(pattern=r"^[!-~]+$", max_length=255)]
    aud: str | list[str]
    azp: str | None = None
    exp: int
    iat: int
    nbf: int | None = None
    nonce: str


class GoogleClaims(GoogleSubjectClaims):
    email: Annotated[str, StringConstraints(min_length=3, max_length=320)]
    email_verified: bool
    name: str | None = Field(default=None, max_length=255)
    picture: str | None = Field(default=None, max_length=2048)


def _verify_claims[T: GoogleSubjectClaims](
    claims_type: type[T], token: str, keys: KeySet, client_id: str, nonce: str
) -> T:
    try:
        verified = jwt.decode(token, keys, algorithms=["RS256"])
        claims = claims_type.model_validate(verified.claims, strict=True)
        jwt.JWTClaimsRegistry(exp={"essential": True}, iat={"essential": True}, leeway=0).validate(
            verified.claims
        )
    except (JoseError, ValueError, TypeError, OverflowError):
        raise InvalidIdentity from None

    if (
        claims.iss not in GOOGLE_ISSUERS
        or claims.aud not in (client_id, [client_id])
        or claims.azp not in (None, client_id)
        or claims.exp <= int(time())
        or not compare_digest(claims.nonce.encode(), nonce.encode())
    ):
        raise InvalidIdentity
    return claims


def verify_subject(token: str, keys: KeySet, client_id: str, nonce: str) -> str:
    return _verify_claims(GoogleSubjectClaims, token, keys, client_id, nonce).sub


def verify_identity(token: str, keys: KeySet, client_id: str, nonce: str) -> GoogleIdentity:
    claims = _verify_claims(GoogleClaims, token, keys, client_id, nonce)
    if (
        not claims.email_verified
        or claims.email.count("@") != 1
        or not all(claims.email.split("@"))
        or any(character.isspace() or ord(character) < 32 for character in claims.email)
    ):
        raise InvalidIdentity
    return GoogleIdentity(claims.sub, UserProfile(claims.email, True, claims.name, claims.picture))


class GoogleOIDC:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.transport = transport

    def client(self) -> AsyncOAuth2Client:
        return AsyncOAuth2Client(
            self.client_id,
            self.client_secret,
            scope="openid email profile",
            redirect_uri=self.redirect_uri,
            code_challenge_method="S256",
            token_endpoint_auth_method="client_secret_post",
            timeout=3,
            follow_redirects=False,
            trust_env=False,
            transport=self.transport,
        )

    async def discovery(self, client: AsyncOAuth2Client) -> Discovery:
        response = await client.request("GET", DISCOVERY, auth=None, withhold_token=True)
        response.raise_for_status()
        metadata = Discovery.model_validate(response.json())
        if (
            metadata.issuer != ISSUER
            or metadata.authorization_endpoint != f"{ISSUER}/o/oauth2/v2/auth"
            or metadata.token_endpoint != "https://oauth2.googleapis.com/token"
            or metadata.jwks_uri != "https://www.googleapis.com/oauth2/v3/certs"
        ):
            raise ProviderUnavailable
        return metadata

    async def authorization_url(self, state: str, nonce: str, verifier: str) -> str:
        try:
            async with timeout(DEADLINE), self.client() as client:
                metadata = await self.discovery(client)
                url, _ = client.create_authorization_url(
                    metadata.authorization_endpoint,
                    state=state,
                    nonce=nonce,
                    code_verifier=verifier,
                )
                return str(url)
        except (TimeoutError, httpx2.HTTPError, ValueError, OAuthError):
            raise ProviderUnavailable from None

    async def authenticate(self, code: str, nonce: str, verifier: str) -> GoogleIdentity:
        try:
            async with timeout(DEADLINE), self.client() as client:
                metadata = await self.discovery(client)
                tokens = await client.fetch_token(
                    metadata.token_endpoint,
                    code=code,
                    code_verifier=verifier,
                    grant_type="authorization_code",
                )
                id_token = tokens.get("id_token")
                if not isinstance(id_token, str) or len(id_token) > 16_384:
                    raise InvalidIdentity
                response = await client.request(
                    "GET", metadata.jwks_uri, withhold_token=True, auth=None
                )
                response.raise_for_status()
                keys = KeySet.import_key_set(response.json())
        except OAuthError as error:
            if error.error == "invalid_grant":
                raise InvalidIdentity from None
            raise ProviderUnavailable from None
        except (
            TimeoutError,
            httpx2.HTTPError,
            ValueError,
            TypeError,
            OverflowError,
            KeyError,
            JoseError,
        ):
            raise ProviderUnavailable from None

        return verify_identity(id_token, keys, self.client_id, nonce)
