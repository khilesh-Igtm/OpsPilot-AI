from base64 import urlsafe_b64encode
from hashlib import sha256
from logging import DEBUG
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx2
import pytest
from joserfc import jwt
from joserfc.jwk import RSAKey
from pydantic import SecretStr, ValidationError

from app.adapters.google_workspace import (
    KEYS_URL,
    REVOKE_URL,
    SCOPES,
    TOKEN_URL,
    GoogleWorkspace,
    WorkspaceError,
)
from app.core.settings import Settings
from app.services.workspace import WorkspaceCipher
from tests.oidc_fixture import ORIGIN, claims

pytestmark = pytest.mark.anyio
NONCE, VERIFIER = "synthetic-nonce", "v" * 43
CLIENT = "synthetic-workspace"
CALLBACK = ORIGIN + "/api/connections/google/callback"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_workspace_scope_pkce_token_refresh_and_revocation() -> None:
    key = RSAKey.generate_key(2048, parameters={"kid": "workspace-test"})
    scopes = "openid " + SCOPES["gmail"]
    endpoints: list[str] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        endpoints.append(url)
        assert "authorization" not in request.headers
        if url == KEYS_URL:
            return httpx2.Response(200, json={"keys": [key.as_dict(private=False)]})
        form = parse_qs(request.content.decode())
        if url == REVOKE_URL:
            assert form == {"token": ["synthetic-refresh"]}
            return httpx2.Response(200)
        assert url == TOKEN_URL
        payload: dict[str, object] = {
            "token_type": "Bearer",
            "expires_in": 3600,
            "access_token": "synthetic-access",
        }
        assert form["client_id"] == [CLIENT]
        if form["grant_type"] == ["authorization_code"]:
            assert form["code_verifier"] == [VERIFIER]
            assert form["redirect_uri"] == [CALLBACK]
            payload.update(
                {
                    "scope": scopes,
                    "refresh_token": "synthetic-refresh",
                    "id_token": jwt.encode(
                        {"alg": "RS256", "kid": "workspace-test"},
                        {
                            name: value
                            for name, value in claims(NONCE).items()
                            if name not in {"email", "email_verified", "name"}
                        }
                        | {"aud": CLIENT},
                        key,
                    ),
                }
            )
        else:
            assert form["grant_type"] == ["refresh_token"]
            assert form["refresh_token"] == ["synthetic-refresh"]
        return httpx2.Response(200, json=payload)

    provider = GoogleWorkspace(
        CLIENT, SecretStr("synthetic-secret"), CALLBACK, httpx2.MockTransport(handle)
    )
    url = urlsplit(provider.authorization_url("state", NONCE, VERIFIER, "gmail"))
    assert (url.scheme, url.netloc) == ("https", "accounts.google.com")
    query = parse_qs(url.query)
    assert set(query["scope"][0].split()) == set(scopes.split())
    assert query["include_granted_scopes"] == ["true"]
    assert query["access_type"] == ["offline"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["code_challenge"] == [
        urlsafe_b64encode(sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
    ]
    assert VERIFIER not in url.query
    grant = await provider.exchange("synthetic-code", NONCE, VERIFIER)
    assert grant.subject == "synthetic-subject"
    assert grant.tokens.scopes == frozenset(scopes.split())
    assert grant.tokens.refresh is not None
    assert "synthetic-access" not in repr(grant)
    refreshed = await provider.refresh(grant.tokens.refresh)
    assert refreshed.refresh is None and refreshed.scopes is None
    await provider.revoke(grant.tokens.refresh)
    assert endpoints == [TOKEN_URL, KEYS_URL, TOKEN_URL, REVOKE_URL]


@pytest.mark.parametrize(
    "overrides",
    [
        {"aud": "synthetic-login"},
        {"azp": "synthetic-login"},
        {"iss": "https://invalid.example"},
        {"nonce": "different-consent"},
        {"exp": 1},
    ],
)
async def test_workspace_exchange_rejects_wrong_identity_claims(
    overrides: dict[str, object],
) -> None:
    key = RSAKey.generate_key(2048, parameters={"kid": "workspace-test"})
    token = jwt.encode(
        {"alg": "RS256", "kid": "workspace-test"},
        claims(NONCE) | {"aud": CLIENT} | overrides,
        key,
    )

    def handle(request: httpx2.Request) -> httpx2.Response:
        if str(request.url) == KEYS_URL:
            return httpx2.Response(200, json={"keys": [key.as_dict(private=False)]})
        assert str(request.url) == TOKEN_URL
        return httpx2.Response(
            200,
            json={
                "token_type": "Bearer",
                "expires_in": 3600,
                "access_token": "synthetic-access",
                "id_token": token,
            },
        )

    provider = GoogleWorkspace(
        CLIENT, SecretStr("synthetic-secret"), CALLBACK, httpx2.MockTransport(handle)
    )
    with pytest.raises(WorkspaceError, match="^invalid$"):
        await provider.exchange("synthetic-code", NONCE, VERIFIER)


@pytest.mark.parametrize(
    ("provider_status", "provider_code", "expected"),
    [
        (400, "invalid_grant", "reconnect"),
        (503, "synthetic-private-detail", "unavailable"),
    ],
)
async def test_provider_refresh_errors_are_sanitized(
    provider_status: int,
    provider_code: str,
    expected: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(DEBUG)
    provider = GoogleWorkspace(
        CLIENT,
        SecretStr("synthetic-secret"),
        CALLBACK,
        httpx2.MockTransport(
            lambda _: httpx2.Response(provider_status, json={"error": provider_code})
        ),
    )
    with pytest.raises(WorkspaceError, match=f"^{expected}$"):
        await provider.refresh(SecretStr("synthetic-refresh"))
    for private in ("synthetic-secret", "synthetic-refresh", "synthetic-private-detail"):
        assert private not in caplog.text


async def test_cipher_is_bound_to_owner_and_purpose() -> None:
    cipher = WorkspaceCipher(bytes(range(32)))
    one, two = uuid4(), uuid4()
    sealed = cipher.seal(one, b"tokens", b"synthetic-secret")
    assert b"synthetic-secret" not in sealed
    assert cipher.seal(one, b"tokens", b"synthetic-secret") != sealed
    assert cipher.open(one, b"tokens", sealed) == b"synthetic-secret"
    nonces = {
        WorkspaceCipher(bytes(range(32))).seal(one, purpose, b"synthetic")[:12]
        for purpose in (b"tokens", b"verifier")
        for _ in range(64)
    }
    assert len(nonces) == 128 and all(len(nonce) == 12 for nonce in nonces)
    for owner, purpose, payload in [
        (two, b"tokens", sealed),
        (one, b"verifier", sealed),
        (one, b"tokens", sealed[:-1] + b"x"),
    ]:
        with pytest.raises(WorkspaceError, match="unavailable"):
            cipher.open(owner, purpose, payload)


async def test_workspace_settings_require_separate_credentials_and_encryption_key() -> None:
    login = Settings(
        frontend_url=ORIGIN,
        session_cookie_secure=False,
        auth_local_development=True,
        google_client_id="synthetic-login",
        google_client_secret=SecretStr("synthetic-login-secret"),
        google_redirect_uri=ORIGIN + "/api/auth/google/callback",
    ).model_dump()
    assert not Settings(**login).workspace_configured
    valid = login | {
        "workspace_client_id": CLIENT,
        "workspace_client_secret": SecretStr("synthetic-secret"),
        "workspace_token_key": SecretStr("01" * 32),
    }
    assert Settings(**valid).workspace_configured
    for invalid in (
        {"workspace_client_id": "synthetic-login"},
        {"workspace_client_secret": SecretStr("")},
        {"workspace_token_key": SecretStr("synthetic-invalid")},
        {"checkpoint_key": SecretStr("01" * 32)},
    ):
        with pytest.raises(ValidationError, match="separate"):
            Settings(**(valid | invalid))
