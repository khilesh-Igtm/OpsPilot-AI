from time import time

import httpx2
import pytest
from joserfc import jwt
from joserfc.jwk import KeySet, RSAKey

from app.adapters.google_oidc import (
    GoogleOIDC,
    InvalidIdentity,
    ProviderUnavailable,
    verify_identity,
)
from tests.oidc_fixture import CLIENT_ID, claims

NONCE = "synthetic-nonce"


@pytest.fixture(scope="module")
def signing_key() -> RSAKey:
    return RSAKey.generate_key(2048, parameters={"kid": "synthetic-key"})


def test_trusted_signed_identity(signing_key: RSAKey) -> None:
    keys = KeySet.import_key_set({"keys": [signing_key.as_dict(private=False)]})
    token = jwt.encode({"alg": "RS256", "kid": "synthetic-key"}, claims(NONCE), signing_key)
    identity = verify_identity(token, keys, CLIENT_ID, NONCE)
    assert identity.subject == "synthetic-subject"
    assert identity.profile.email_verified


@pytest.mark.parametrize(
    ("claim", "value"),
    [
        ("iss", "https://example.test"),
        ("aud", "other-client"),
        ("azp", "other-client"),
        ("nonce", "wrong"),
        ("exp", 1),
        ("iat", int(time()) + 3600),
        ("nbf", int(time()) + 3600),
        ("email_verified", False),
        ("email_verified", "true"),
        ("sub", ""),
        ("email", "bad\n@example.test"),
    ],
)
def test_invalid_signed_claim(signing_key: RSAKey, claim: str, value: object) -> None:
    keys = KeySet.import_key_set({"keys": [signing_key.as_dict(private=False)]})
    token = jwt.encode(
        {"alg": "RS256", "kid": "synthetic-key"}, {**claims(NONCE), claim: value}, signing_key
    )
    with pytest.raises(InvalidIdentity):
        verify_identity(token, keys, CLIENT_ID, NONCE)


def test_untrusted_signature(signing_key: RSAKey) -> None:
    untrusted = RSAKey.generate_key(2048, parameters={"kid": "synthetic-key"})
    keys = KeySet.import_key_set({"keys": [signing_key.as_dict(private=False)]})
    token = jwt.encode({"alg": "RS256", "kid": "synthetic-key"}, claims(NONCE), untrusted)
    with pytest.raises(InvalidIdentity):
        verify_identity(token, keys, CLIENT_ID, NONCE)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_failed_discovery_is_sanitized() -> None:
    def fail(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("synthetic-private-detail", request=request)

    provider = GoogleOIDC(
        "id", "secret", "https://example.test/callback", httpx2.MockTransport(fail)
    )
    with pytest.raises(ProviderUnavailable) as error:
        await provider.authorization_url("state", "nonce", "verifier")
    assert "synthetic-private-detail" not in str(error.value)
