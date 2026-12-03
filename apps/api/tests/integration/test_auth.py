import asyncio
from collections.abc import AsyncIterator
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx2
import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.settings import Settings
from app.db.database import Database
from app.main import app, lifespan
from app.models import LoginSession
from app.repositories.auth import AuthRepository
from app.services.auth import token_hash
from tests.oidc_fixture import CLIENT_ID, ORIGIN, FakeGoogle

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]
LOGIN = "/api/auth/google/login"
CALLBACK = "/api/auth/google/callback"
ME = "/api/auth/me"
LOGOUT = "/api/auth/logout"
SESSION = "opspilot_session"


@pytest.fixture
async def auth(
    database: Database, monkeypatch: pytest.MonkeyPatch, anyio_backend: str
) -> AsyncIterator[tuple[httpx2.AsyncClient, FakeGoogle]]:
    monkeypatch.setenv("OPSPILOT_GOOGLE_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("OPSPILOT_GOOGLE_CLIENT_SECRET", "synthetic-client-secret")
    monkeypatch.setenv("OPSPILOT_FRONTEND_URL", ORIGIN)
    monkeypatch.setenv("OPSPILOT_GOOGLE_REDIRECT_URI", ORIGIN + CALLBACK)
    monkeypatch.setenv("OPSPILOT_SESSION_COOKIE_SECURE", "false")
    monkeypatch.setenv("OPSPILOT_AUTH_LOCAL_DEVELOPMENT", "true")
    fake = FakeGoogle()
    async with lifespan(app):
        app.state.google = fake.provider()
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app), base_url=ORIGIN
        ) as client:
            yield client, fake


async def begin(client: httpx2.AsyncClient, fake: FakeGoogle, code: str = "synthetic-code") -> str:
    response = await client.get(LOGIN)
    assert response.status_code == 303
    parsed = urlsplit(response.headers["location"])
    assert parsed.hostname == "accounts.google.com"
    query = parse_qs(parsed.query)
    assert set(query["scope"][0].split()) == {"openid", "email", "profile"}
    assert query["code_challenge_method"] == ["S256"]
    assert "access_type" not in query
    assert "HttpOnly" in response.headers["set-cookie"]
    fake.codes[code] = query["nonce"][0], query["code_challenge"][0]
    return query["state"][0]


async def success(
    client: httpx2.AsyncClient, fake: FakeGoogle, code: str = "synthetic-code"
) -> str:
    state = await begin(client, fake, code)
    response = await client.get(
        CALLBACK, params={"state": state, "code": code, "next": "//evil.test"}
    )
    assert response.headers["location"] == ORIGIN + "/account"
    assert response.headers["cache-control"] == "no-store"
    cookies = response.headers.get_list("set-cookie")
    assert len(cookies) == 2
    assert all("domain=" not in cookie.lower() for cookie in cookies)
    assert "HttpOnly" in cookies[0] and "SameSite=lax" in cookies[0]
    assert "Max-Age=604800" in cookies[0]
    return client.cookies[SESSION]


async def test_login_rotation_me_and_logout(
    auth: tuple[httpx2.AsyncClient, FakeGoogle], database: Database
) -> None:
    client, fake = auth
    assert (await client.get(ME)).status_code == 401
    first = await success(client, fake)
    old = (await client.get(ME)).json()
    assert set(old) == {"user", "csrf_token"}
    assert set(old["user"]) == {"id", "email", "display_name"}
    assert first not in str(old)
    fake.claim_overrides["email"] = "updated@example.test"
    second = await success(client, fake)
    current = (await client.get(ME)).json()
    assert first != second and old["user"]["id"] == current["user"]["id"]
    assert current["user"]["email"] == "updated@example.test"
    async with database.engine.connect() as connection:
        rows = (await connection.execute(text("SELECT token_hash, revoked_at FROM sessions"))).all()
    revocations = {row[0]: row[1] for row in rows}
    assert revocations[token_hash(first)] is not None
    assert revocations[token_hash(second)] is None
    assert (await client.post(LOGOUT, headers={"origin": "https://evil.test"})).status_code == 403
    assert (await client.post(LOGOUT)).status_code == 403
    assert (await client.post(LOGOUT, headers={"origin": ORIGIN})).status_code == 403
    assert (
        await client.post(LOGOUT, headers={"origin": ORIGIN, "x-csrf-token": old["csrf_token"]})
    ).status_code == 403
    headers = {"origin": ORIGIN, "x-csrf-token": current["csrf_token"]}
    assert (await client.post(LOGOUT, headers=headers)).status_code == 204
    assert (await client.post(LOGOUT, headers={"origin": ORIGIN})).status_code == 204
    assert (await client.get(ME, headers={"cookie": f"{SESSION}={second}"})).status_code == 401


@pytest.mark.parametrize("variant", ["missing", "wrong", "binding", "expired", "duplicate"])
async def test_invalid_transaction(
    auth: tuple[httpx2.AsyncClient, FakeGoogle], database: Database, variant: str
) -> None:
    client, fake = auth
    state = await begin(client, fake)
    params = [("code", "synthetic-code")]
    if variant != "missing":
        params.append(("state", "x" * 43 if variant == "wrong" else state))
    if variant == "duplicate":
        params.append(("state", state))
    if variant == "binding":
        client.cookies.clear()
    if variant == "expired":
        async with database.engine.begin() as connection:
            await connection.execute(text("UPDATE oauth_transactions SET expires_at = now()"))
    response = await client.get(CALLBACK, params=urlencode(params))
    assert response.headers["location"] == ORIGIN + "/?auth=invalid"
    assert fake.token_requests == 0


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ("denied", "denied"),
        ("transport", "unavailable"),
        ("nonce", "invalid"),
    ],
)
async def test_failed_callback_is_consumed(
    auth: tuple[httpx2.AsyncClient, FakeGoogle], failure: str, expected: str
) -> None:
    client, fake = auth
    state = await begin(client, fake)
    browser = client.cookies["opspilot_oauth"]
    fake.fail = failure == "transport"
    if failure == "nonce":
        fake.claim_overrides["nonce"] = "bad"
    params = {"state": state}
    params.update({"error": "access_denied"} if failure == "denied" else {"code": "synthetic-code"})
    params["error_description"] = "synthetic-private-detail"
    response = await client.get(CALLBACK, params=params)
    assert response.headers["location"] == ORIGIN + "/?auth=" + expected
    assert SESSION not in client.cookies
    replay = await client.get(
        CALLBACK, params=params, headers={"cookie": f"opspilot_oauth={browser}"}
    )
    assert replay.headers["location"] == ORIGIN + "/?auth=invalid"
    assert fake.token_requests == (0 if failure == "denied" else 1)
    assert "synthetic-private-detail" not in response.text


async def test_expired_inactive_and_invalid_sessions(
    auth: tuple[httpx2.AsyncClient, FakeGoogle], database: Database
) -> None:
    client, fake = auth
    token = await success(client, fake)
    assert (await client.get(ME, headers={"cookie": f"{SESSION}=invalid"})).status_code == 401
    async with database.engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE sessions SET created_at = now() - interval '2 days', "
                "expires_at = now() - interval '1 day' WHERE token_hash = :token"
            ),
            {"token": token_hash(token)},
        )
    assert (await client.get(ME)).status_code == 401
    await success(client, fake)
    async with database.engine.begin() as connection:
        await connection.execute(text("UPDATE users SET is_active = false"))
    assert (await client.get(ME)).status_code == 401
    state = await begin(client, fake)
    response = await client.get(CALLBACK, params={"state": state, "code": "synthetic-code"})
    assert response.headers["location"] == ORIGIN + "/?auth=invalid"


async def test_concurrent_flows_and_replay(
    auth: tuple[httpx2.AsyncClient, FakeGoogle], database: Database
) -> None:
    client, fake = auth
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url=ORIGIN) as other:
        first, second = await asyncio.gather(
            begin(client, fake, "code-a"), begin(other, fake, "code-b")
        )
        binding = client.cookies["opspilot_oauth"]
        responses = await asyncio.gather(
            client.get(CALLBACK, params={"state": first, "code": "code-a"}),
            other.get(CALLBACK, params={"state": second, "code": "code-b"}),
            client.get(
                CALLBACK,
                params={"state": first, "code": "code-a"},
                headers={"cookie": f"opspilot_oauth={binding}"},
            ),
        )
    assert sorted(response.headers["location"] for response in responses) == [
        ORIGIN + "/?auth=invalid",
        ORIGIN + "/account",
        ORIGIN + "/account",
    ]
    assert fake.token_requests == 2
    async with database.engine.connect() as connection:
        assert (await connection.execute(text("SELECT count(*) FROM users"))).scalar_one() == 1
        assert (await connection.execute(text("SELECT count(*) FROM sessions"))).scalar_one() == 2


async def test_db_failure_rolls_back_provisioning(
    auth: tuple[httpx2.AsyncClient, FakeGoogle], database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, fake = auth

    def fail(_repository: AuthRepository, _session: LoginSession) -> None:
        raise SQLAlchemyError("synthetic-private-detail")

    monkeypatch.setattr(AuthRepository, "add_session", fail)
    state = await begin(client, fake)
    response = await client.get(CALLBACK, params={"state": state, "code": "synthetic-code"})
    assert response.headers["location"] == ORIGIN + "/?auth=unavailable"
    assert SESSION not in client.cookies
    assert "synthetic-private-detail" not in response.text
    async with database.engine.connect() as connection:
        assert (await connection.execute(text("SELECT count(*) FROM users"))).scalar_one() == 0
        assert (
            await connection.execute(text("SELECT count(*) FROM oauth_transactions"))
        ).scalar_one() == 0


async def test_production_cookie_attributes(auth: tuple[httpx2.AsyncClient, FakeGoogle]) -> None:
    _, fake = auth
    origin = "https://app.example.test"
    app.state.settings = Settings(
        frontend_url=origin, google_redirect_uri=origin + CALLBACK, session_cookie_secure=True
    )
    app.state.google = fake.provider(origin)
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url=origin) as client:
        state = await begin(client, fake)
        response = await client.get(CALLBACK, params={"state": state, "code": "synthetic-code"})
        session = next(
            value
            for value in response.headers.get_list("set-cookie")
            if value.startswith("__Host-opspilot_session=")
        )
        assert "Secure" in session and "HttpOnly" in session and "SameSite=lax" in session
        assert "Path=/" in session and "domain=" not in session.lower()
        assert "expires=" in session.lower()
