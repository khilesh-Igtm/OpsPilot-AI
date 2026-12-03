from base64 import urlsafe_b64encode
from hashlib import sha256
from time import time
from urllib.parse import parse_qs

import httpx2
from joserfc import jwt
from joserfc.jwk import RSAKey

from app.adapters.google_oidc import DISCOVERY, ISSUER, GoogleOIDC

CLIENT_ID = "synthetic-client"
ORIGIN = "http://127.0.0.1:3000"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
JWKS_ENDPOINT = "https://www.googleapis.com/oauth2/v3/certs"


def claims(nonce: str) -> dict[str, object]:
    now = int(time())
    return {
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "sub": "synthetic-subject",
        "iat": now,
        "exp": now + 120,
        "nonce": nonce,
        "email": "synthetic@example.test",
        "email_verified": True,
        "name": "Synthetic User",
    }


class FakeGoogle:
    def __init__(self) -> None:
        self.key = RSAKey.generate_key(2048, parameters={"kid": "synthetic-key"})
        self.codes: dict[str, tuple[str, str]] = {}
        self.token_requests = 0
        self.fail = False
        self.claim_overrides: dict[str, object] = {}

    def provider(self, origin: str = ORIGIN) -> GoogleOIDC:
        return GoogleOIDC(
            CLIENT_ID,
            "synthetic-client-secret",
            origin + "/api/auth/google/callback",
            httpx2.MockTransport(self.handle),
        )

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        if url == DISCOVERY:
            return httpx2.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": ISSUER + "/o/oauth2/v2/auth",
                    "token_endpoint": TOKEN_ENDPOINT,
                    "jwks_uri": JWKS_ENDPOINT,
                },
            )
        if url == TOKEN_ENDPOINT:
            self.token_requests += 1
            if self.fail:
                raise httpx2.ReadTimeout("synthetic transport failure", request=request)
            form = parse_qs(request.content.decode())
            nonce, expected_challenge = self.codes[form["code"][0]]
            verifier = form["code_verifier"][0]
            challenge = urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip("=")
            assert challenge == expected_challenge
            assert form["grant_type"] == ["authorization_code"]
            assert form["client_id"] == [CLIENT_ID]
            assert form["client_secret"] == ["synthetic-client-secret"]
            encoded = jwt.encode(
                {"alg": "RS256", "kid": "synthetic-key"},
                {**claims(nonce), **self.claim_overrides},
                self.key,
            )
            return httpx2.Response(
                200,
                json={
                    "id_token": encoded,
                    "access_token": "synthetic-provider-access",
                    "token_type": "Bearer",
                },
            )
        if url == JWKS_ENDPOINT:
            assert "authorization" not in request.headers
            return httpx2.Response(200, json={"keys": [self.key.as_dict(private=False)]})
        raise AssertionError("Unexpected provider URL")
