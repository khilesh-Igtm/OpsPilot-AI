import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import UUID, uuid4

import httpx2
import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.llm import generation_policy
from app.core.settings import Settings
from app.db.database import Database
from app.db.ownership import OwnerScope
from app.main import app, lifespan
from app.models import LoginSession, User
from app.repositories.auth import AuthRepository
from app.repositories.users import UserProfile, UserRepository
from app.schemas.llm import (
    AssistantTurn,
    FinishReason,
    GenerationRequest,
    GenerationResult,
    ToolTurnRequest,
)
from app.services.auth import token_hash
from app.services.demo_tools import demo_registry
from app.services.llm import LLMService
from app.services.tool_runner import ToolRunner
from tests.llm_fixture import ScriptedProvider
from tests.oidc_fixture import CLIENT_ID, ORIGIN, FakeGoogle

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]
LOGIN = "/api/auth/google/login"
CALLBACK = "/api/auth/google/callback"
ME = "/api/auth/me"
LOGOUT = "/api/auth/logout"
SESSIONS = "/api/auth/sessions"
LOGOUT_ALL = "/api/auth/logout-all"
ACTIVITY = "/api/auth/activity"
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
                "last_activity_at = now() - interval '2 days', "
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


async def mutation_headers(client: httpx2.AsyncClient) -> dict[str, str]:
    response = await client.get(ME)
    assert response.status_code == 200
    return {"origin": ORIGIN, "x-csrf-token": response.json()["csrf_token"]}


@pytest.mark.parametrize("path", ["/api/v1/llm/generate", "/api/v1/llm/tools/generate"])
async def test_generation_uses_real_session_and_csrf(
    auth: tuple[httpx2.AsyncClient, FakeGoogle],
    path: str,
) -> None:
    client, fake = auth
    calls = 0

    async def generate(request: GenerationRequest) -> GenerationResult:
        nonlocal calls
        calls += 1
        assert request.prompt == "Synthetic prompt."
        return GenerationResult(
            text="Synthetic answer.", finish_reason=FinishReason.STOP, usage=None
        )

    class ToolReady(ScriptedProvider):
        async def generate_tool_turn(self, request: ToolTurnRequest) -> AssistantTurn:
            result = await self.generate(GenerationRequest(prompt=request.prompt))
            return AssistantTurn(result.text, result.finish_reason, result.usage)

    app.state.llm = LLMService(
        ToolReady(generate),
        generation_policy(Settings()),
        tool_runner=ToolRunner(demo_registry(), max_output_tokens=512),
    )
    payload = {"prompt": "Synthetic prompt."}
    assert (await client.post(path, json=payload)).status_code == 401
    await success(client, fake)
    assert (await client.post(path, json=payload, headers={"origin": ORIGIN})).status_code == 403
    headers = await mutation_headers(client)
    assert (
        await client.post(path, json=payload, headers=headers | {"origin": "https://other.test"})
    ).status_code == 403
    assert (await client.post(path, json=payload, headers=headers)).status_code == 200
    assert (await client.post(LOGOUT, headers=headers)).status_code == 204
    assert (await client.post(path, json=payload, headers=headers)).status_code == 401
    assert calls == 1


@pytest.mark.parametrize("value", ["", "a" * 8192, "!" * 43, "x" * 43])
async def test_invalid_session_cookies_fail_closed(
    auth: tuple[httpx2.AsyncClient, FakeGoogle], value: str
) -> None:
    client, _ = auth
    response = await client.get(SESSIONS, headers={"cookie": f"{SESSION}={value}"})
    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("boundary", ["idle", "absolute"])
async def test_exact_expiration_boundary(
    auth: tuple[httpx2.AsyncClient, FakeGoogle],
    database: Database,
    monkeypatch: pytest.MonkeyPatch,
    boundary: str,
) -> None:
    client, fake = auth
    created = datetime(2026, 1, 1, tzinfo=UTC)
    now = created
    monkeypatch.setattr("app.services.auth.utc_now", lambda: now)
    await success(client, fake)
    deadline = created + timedelta(days=1 if boundary == "idle" else 7)
    if boundary == "absolute":
        async with database.engine.begin() as connection:
            await connection.execute(
                text("UPDATE sessions SET last_activity_at = :active"),
                {"active": deadline - timedelta(minutes=1)},
            )
    now = deadline - timedelta(microseconds=1)
    headers = await mutation_headers(client)
    assert (await client.get(SESSIONS)).status_code == 200
    now = deadline
    assert (await client.get(ME)).status_code == 401
    assert (await client.post(ACTIVITY, headers=headers)).status_code == 401
    now = deadline + timedelta(microseconds=1)
    assert (await client.get(SESSIONS)).status_code == 401


async def test_only_verified_activity_updates_and_absolute_expiry_is_unchanged(
    auth: tuple[httpx2.AsyncClient, FakeGoogle], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, fake = auth
    created = datetime(2026, 1, 1, tzinfo=UTC)
    now = created
    monkeypatch.setattr("app.services.auth.utc_now", lambda: now)
    await success(client, fake)
    headers = await mutation_headers(client)
    initial = (await client.get(SESSIONS)).json()[0]
    assert initial["current"]
    now = created + timedelta(seconds=299)
    assert (await client.post(ACTIVITY, headers=headers)).status_code == 204
    assert (await client.get(SESSIONS)).json()[0] == initial

    now = created + timedelta(seconds=300)
    assert (await client.post(ACTIVITY, headers={"origin": ORIGIN})).status_code == 403
    assert (
        await client.post(ACTIVITY, headers={**headers, "origin": "http://evil.test"})
    ).status_code == 403
    assert (await client.get(ME)).status_code == 200
    assert (await client.get(SESSIONS)).json()[0] == initial

    assert (await client.post(ACTIVITY, headers=headers)).status_code == 204
    updated = (await client.get(SESSIONS)).json()[0]
    assert datetime.fromisoformat(updated["last_activity_at"]) == now
    assert updated["expires_at"] == initial["expires_at"]
    now += timedelta(seconds=299)
    assert (await client.post(ACTIVITY, headers=headers)).status_code == 204
    assert (await client.get(SESSIONS)).json()[0] == updated


async def test_owned_list_revocation_and_current_cookie(
    auth: tuple[httpx2.AsyncClient, FakeGoogle],
) -> None:
    client, fake = auth
    await success(client, fake, "owner")
    headers = await mutation_headers(client)
    async with (
        httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url=ORIGIN) as another,
        httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url=ORIGIN) as outsider,
    ):
        await success(another, fake, "other-session")
        fake.claim_overrides["sub"] = "other-subject"
        await success(outsider, fake, "unrelated-user")
        outside = (await outsider.get(SESSIONS)).json()[0]["id"]
        response = await client.get(SESSIONS)
        assert response.headers["cache-control"] == "no-store"
        items = response.json()
        assert len(items) == 2
        assert all(
            set(row) == {"id", "created_at", "last_activity_at", "expires_at", "current"}
            for row in items
        )
        current = next(row["id"] for row in items if row["current"])
        other = next(row["id"] for row in items if not row["current"])
        assert outside not in {current, other}
        foreign = await client.delete(f"{SESSIONS}/{outside}", headers=headers)
        absent = await client.delete(f"{SESSIONS}/{uuid4()}", headers=headers)
        assert foreign.status_code == absent.status_code == 404
        assert foreign.json() == absent.json()
        assert (
            await client.delete(f"{SESSIONS}/{other}", headers={**headers, "x-csrf-token": "bad"})
        ).status_code == 403
        assert (await client.delete(f"{SESSIONS}/{other}", headers=headers)).status_code == 204
        assert (await client.delete(f"{SESSIONS}/{other}", headers=headers)).status_code == 204
        assert (await another.get(ME)).status_code == 401
        assert (await outsider.get(ME)).status_code == 200
        signed_out = await client.delete(f"{SESSIONS}/{current}", headers=headers)
        assert signed_out.status_code == 204
        assert "Max-Age=0" in signed_out.headers["set-cookie"]
        assert SESSION not in client.cookies
        assert (await client.get(ME)).status_code == 401


async def test_activity_waiting_for_revocation_cannot_resurrect_session(
    auth: tuple[httpx2.AsyncClient, FakeGoogle], database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, fake = auth
    created = datetime(2026, 1, 1, tzinfo=UTC)
    now = created
    monkeypatch.setattr("app.services.auth.utc_now", lambda: now)
    await success(client, fake)
    headers = await mutation_headers(client)
    now += timedelta(minutes=6)
    attempted_lock = asyncio.Event()
    original = AuthRepository.lock_session

    async def signal_lock(repo: AuthRepository, session_id: UUID, scope: OwnerScope) -> None:
        attempted_lock.set()
        await original(repo, session_id, scope)

    monkeypatch.setattr(AuthRepository, "lock_session", signal_lock)
    async with asyncio.timeout(10):
        async with database.engine.begin() as connection:
            await connection.execute(
                text("UPDATE sessions SET revoked_at = :revoked"), {"revoked": now}
            )
            activity = asyncio.create_task(client.post(ACTIVITY, headers=headers))
            await attempted_lock.wait()
        assert (await activity).status_code == 204

    async with database.engine.connect() as connection:
        assert (
            await connection.execute(text("SELECT last_activity_at FROM sessions"))
        ).scalar_one() == created
    assert (await client.post(ACTIVITY, headers=headers)).status_code == 401


@pytest.mark.parametrize("first", ["login", "logout"])
async def test_concurrent_login_and_logout_all_ordering(
    auth: tuple[httpx2.AsyncClient, FakeGoogle], monkeypatch: pytest.MonkeyPatch, first: str
) -> None:
    client, fake = auth
    await success(client, fake, "original")
    headers = await mutation_headers(client)
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url=ORIGIN) as incoming:
        state = await begin(incoming, fake, "concurrent")
        first_locked = asyncio.Event()
        second_attempted = asyncio.Event()
        release = asyncio.Event()
        lock_user = AuthRepository.lock_user
        upsert = UserRepository.upsert_google

        async def observed_lock(repo: AuthRepository, scope: OwnerScope) -> None:
            if first == "login":
                second_attempted.set()
            await lock_user(repo, scope)
            if first == "logout":
                first_locked.set()
                await release.wait()

        async def observed_upsert(
            repo: UserRepository, subject: str, profile: UserProfile
        ) -> User | None:
            if first == "logout":
                second_attempted.set()
            user = await upsert(repo, subject, profile)
            if first == "login":
                first_locked.set()
                await release.wait()
            return user

        monkeypatch.setattr(AuthRepository, "lock_user", observed_lock)
        monkeypatch.setattr(UserRepository, "upsert_google", observed_upsert)
        awaitables = {
            "login": incoming.get(CALLBACK, params={"state": state, "code": "concurrent"}),
            "logout": client.post(LOGOUT_ALL, headers=headers),
        }
        async with asyncio.timeout(10):
            async with asyncio.TaskGroup() as group:
                earlier = group.create_task(awaitables.pop(first))
                await first_locked.wait()
                later = group.create_task(next(iter(awaitables.values())))
                await second_attempted.wait()
                release.set()
        assert sorted([earlier.result().status_code, later.result().status_code]) == [204, 303]
        assert SESSION not in client.cookies
        assert (await client.get(ME)).status_code == 401
        assert (await incoming.get(ME)).status_code == (401 if first == "login" else 200)


async def test_logout_all_rolls_back_when_database_operation_fails(
    auth: tuple[httpx2.AsyncClient, FakeGoogle], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, fake = auth
    await success(client, fake)
    headers = await mutation_headers(client)
    original = AuthRepository.revoke_all

    async def fail(repo: AuthRepository, scope: OwnerScope, now: datetime) -> None:
        await original(repo, scope, now)
        raise SQLAlchemyError("private-synthetic-error")

    monkeypatch.setattr(AuthRepository, "revoke_all", fail)
    result = await client.post(LOGOUT_ALL, headers=headers)
    assert result.status_code == 503
    assert "private-synthetic-error" not in result.text
    assert "set-cookie" not in result.headers
    assert (await client.get(ME)).status_code == 200
