import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from uuid import UUID, uuid4

import httpx2
import pytest
from fastapi import FastAPI, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.api.auth import router
from app.api.authorization import CurrentOwner, OwnerMutation, parse_resource_id, resource_not_found
from app.core.settings import Settings
from app.db.database import Database
from app.models import LoginSession, User
from app.repositories.auth import AuthRepository
from app.services.auth import csrf_token, token_hash
from tests.oidc_fixture import CLIENT_ID, ORIGIN, FakeGoogle

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]
AUTH = "/api/auth"
RESOURCES = "/fixture/resources"
SPOOFED_IDENTITY = ("x-user-id", "x-forwarded-user", "x-role", "authorization")


class FixtureBase(DeclarativeBase):
    pass


class FixtureResource(FixtureBase):
    __tablename__ = "authorization_test_resources"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(index=True)
    name: Mapped[str]


class ResourceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str


class ResourceView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str


def fixture_app(database: Database) -> FastAPI:
    app = FastAPI()
    app.include_router(router)

    @app.post(RESOURCES, status_code=201)
    async def create(body: ResourceInput, owner: OwnerMutation) -> ResourceView:
        async with database.sessions.begin() as session:
            row = FixtureResource(user_id=owner.scope.user_id, name=body.name)
            session.add(row)
            await session.flush()
            return ResourceView.model_validate(row)

    @app.get(RESOURCES)
    async def listing(owner: CurrentOwner) -> list[ResourceView]:
        async with database.sessions() as session:
            rows = await session.scalars(
                select(FixtureResource).where(owner.scope.owns(FixtureResource.user_id))
            )
            return [ResourceView.model_validate(row) for row in rows]

    @app.get(RESOURCES + "/{resource_id}")
    async def read(resource_id: str, owner: CurrentOwner) -> ResourceView:
        target = parse_resource_id(resource_id, "Resource")
        async with database.sessions() as session:
            row = await session.scalar(
                select(FixtureResource).where(
                    FixtureResource.id == target, owner.scope.owns(FixtureResource.user_id)
                )
            )
            if row is None:
                raise resource_not_found("Resource")
            return ResourceView.model_validate(row)

    @app.patch(RESOURCES + "/{resource_id}")
    async def patch(resource_id: str, body: ResourceInput, owner: OwnerMutation) -> ResourceView:
        target = parse_resource_id(resource_id, "Resource")
        async with database.sessions.begin() as session:
            row = await session.scalar(
                update(FixtureResource)
                .where(FixtureResource.id == target, owner.scope.owns(FixtureResource.user_id))
                .values(name=body.name)
                .returning(FixtureResource)
            )
            if row is None:
                raise resource_not_found("Resource")
            return ResourceView.model_validate(row)

    @app.delete(RESOURCES + "/{resource_id}", status_code=204)
    async def remove(resource_id: str, owner: OwnerMutation) -> Response:
        target = parse_resource_id(resource_id, "Resource")
        async with database.sessions.begin() as session:
            removed = await session.scalar(
                delete(FixtureResource)
                .where(FixtureResource.id == target, owner.scope.owns(FixtureResource.user_id))
                .returning(FixtureResource.id)
            )
            if removed is None:
                raise resource_not_found("Resource")
        return Response(status_code=204)

    return app


@dataclass
class Caller:
    http: httpx2.AsyncClient
    user_id: UUID
    session_id: UUID
    headers: dict[str, str]


async def add_caller(database: Database, client: httpx2.AsyncClient, label: str) -> Caller:
    token = token_urlsafe(32)
    now = datetime.now(UTC)
    async with database.sessions.begin() as session:
        user = User(google_sub=label, email=f"{label}@example.test", email_verified=True)
        session.add(user)
        await session.flush()
        login = LoginSession(
            user_id=user.id,
            token_hash=token_hash(token),
            created_at=now,
            last_activity_at=now,
            expires_at=now + timedelta(hours=1),
        )
        session.add(login)
        await session.flush()
        caller = Caller(
            client, user.id, login.id, {"origin": ORIGIN, "x-csrf-token": csrf_token(token)}
        )
    client.cookies.set("opspilot_session", token)
    return caller


@pytest.fixture
async def callers(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[httpx2.AsyncClient, Caller, Caller]]:
    monkeypatch.setenv("OPSPILOT_GOOGLE_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("OPSPILOT_GOOGLE_CLIENT_SECRET", "synthetic-client-secret")
    monkeypatch.setenv("OPSPILOT_FRONTEND_URL", ORIGIN)
    monkeypatch.setenv("OPSPILOT_GOOGLE_REDIRECT_URI", ORIGIN + AUTH + "/google/callback")
    monkeypatch.setenv("OPSPILOT_SESSION_COOKIE_SECURE", "false")
    monkeypatch.setenv("OPSPILOT_AUTH_LOCAL_DEVELOPMENT", "true")

    app = fixture_app(database)
    app.state.settings = Settings()
    app.state.database = database
    app.state.google = FakeGoogle().provider()
    transport = httpx2.ASGITransport(app)
    async with database.engine.begin() as connection:
        await connection.run_sync(FixtureBase.metadata.create_all)
    try:
        async with (
            httpx2.AsyncClient(transport=transport, base_url=ORIGIN) as anonymous,
            httpx2.AsyncClient(transport=transport, base_url=ORIGIN) as alice,
            httpx2.AsyncClient(transport=transport, base_url=ORIGIN) as bob,
        ):
            yield (
                anonymous,
                await add_caller(database, alice, "alice"),
                await add_caller(database, bob, "bob"),
            )
    finally:
        async with database.engine.begin() as connection:
            await connection.run_sync(FixtureBase.metadata.drop_all)


async def test_direct_session_authorization(
    callers: tuple[httpx2.AsyncClient, Caller, Caller],
) -> None:
    anonymous, alice, bob = callers
    spoofed = dict.fromkeys(SPOOFED_IDENTITY, str(bob.user_id))
    for method, path in [
        ("GET", "/me"),
        ("GET", "/sessions"),
        ("POST", "/activity"),
        ("POST", "/logout-all"),
        ("DELETE", f"/sessions/{bob.session_id}"),
    ]:
        denied = await anonymous.request(method, AUTH + path, headers=spoofed)
        assert denied.status_code == 401
        assert denied.headers["cache-control"] == "no-store"

    listed = await alice.http.get(AUTH + "/sessions", headers=spoofed)
    assert [item["id"] for item in listed.json()] == [str(alice.session_id)]
    assert (await alice.http.get(AUTH + "/me", headers=spoofed)).json()["user"]["id"] == str(
        alice.user_id
    )

    for target in (str(bob.session_id), str(uuid4()), alice.session_id.hex, "malformed"):
        denied = await alice.http.delete(
            AUTH + f"/sessions/{target}", headers=alice.headers | spoofed
        )
        assert (denied.status_code, denied.json()) == (404, {"detail": "Session not found"})
        assert denied.headers["cache-control"] == "no-store"
    assert (await bob.http.get(AUTH + "/me")).status_code == 200

    url = AUTH + f"/sessions/{alice.session_id}"
    for headers in (
        {},
        {"origin": ORIGIN},
        alice.headers | {"origin": "https://example.test"},
        alice.headers | {"x-csrf-token": bob.headers["x-csrf-token"]},
    ):
        assert (await alice.http.delete(url, headers=headers)).status_code == 403
    assert (await alice.http.delete(url, headers=alice.headers)).status_code == 204
    assert (await alice.http.get(AUTH + "/me")).status_code == 401
    assert (await bob.http.get(AUTH + "/me")).status_code == 200


async def create_resource(caller: Caller) -> str:
    response = await caller.http.post(RESOURCES, json={"name": "original"}, headers=caller.headers)
    assert response.status_code == 201
    return str(response.json()["id"])


async def test_two_user_crud_isolation(
    callers: tuple[httpx2.AsyncClient, Caller, Caller],
) -> None:
    anonymous, alice, bob = callers
    resource_id = await create_resource(bob)
    alice_id = await create_resource(alice)
    url = RESOURCES + "/" + resource_id

    assert (await anonymous.get(url)).status_code == 401
    assert (await alice.http.get(RESOURCES, params={"user_id": str(bob.user_id)})).json() == [
        {"id": alice_id, "name": "original"}
    ]
    for method in ("GET", "PATCH", "DELETE"):
        payload = {"name": "changed"} if method == "PATCH" else None
        response = await alice.http.request(method, url, headers=alice.headers, json=payload)
        assert response.status_code == 404

    for field in ("id", "user_id", "owner_id", "role"):
        payload = {"name": "overposted", field: str(bob.user_id)}
        assert (
            await alice.http.post(RESOURCES, json=payload, headers=alice.headers)
        ).status_code == 422
        assert (await bob.http.patch(url, json=payload, headers=bob.headers)).status_code == 422
    assert (await bob.http.get(url)).json() == {"id": resource_id, "name": "original"}
    assert (
        await bob.http.patch(url, json={"name": "updated"}, headers=bob.headers)
    ).status_code == 200
    assert (await bob.http.get(url)).json() == {"id": resource_id, "name": "updated"}
    assert (await bob.http.delete(url, headers=bob.headers)).status_code == 204
    assert (await bob.http.get(url)).status_code == 404


@pytest.mark.parametrize("method", ["PATCH", "DELETE"])
async def test_mutation_rechecks_ownership_after_row_lock(
    database: Database, callers: tuple[httpx2.AsyncClient, Caller, Caller], method: str
) -> None:
    _, alice, bob = callers
    resource_id = await create_resource(alice)
    url = RESOURCES + "/" + resource_id
    command = "UPDATE" if method == "PATCH" else "DELETE"

    async def attempt() -> httpx2.Response:
        if method == "PATCH":
            return await alice.http.patch(url, json={"name": "changed"}, headers=alice.headers)
        return await alice.http.delete(url, headers=alice.headers)

    async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
        async with database.engine.begin() as connection:
            await connection.execute(
                update(FixtureResource)
                .where(FixtureResource.id == UUID(resource_id))
                .values(user_id=bob.user_id)
            )
            pending = tasks.create_task(attempt())
            async with database.engine.connect() as observer:
                while not await observer.scalar(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM pg_stat_activity "
                        "WHERE usename = current_user AND wait_event_type = 'Lock' "
                        "AND query LIKE :command)"
                    ),
                    {"command": f"{command}%authorization_test_resources%"},
                ):
                    await observer.rollback()
                    assert not pending.done()
                    await asyncio.sleep(0.01)
    assert pending.result().status_code == 404
    assert (await bob.http.get(url)).json() == {"id": resource_id, "name": "original"}


@pytest.mark.parametrize("variant", ["disabled", "deleted", "expired", "revoked"])
async def test_invalid_principal_denied(
    database: Database, callers: tuple[httpx2.AsyncClient, Caller, Caller], variant: str
) -> None:
    _, alice, bob = callers
    async with database.sessions.begin() as session:
        if variant == "disabled":
            statement = update(User).where(User.id == alice.user_id).values(is_active=False)
        elif variant == "deleted":
            await session.execute(delete(User).where(User.id == alice.user_id))
            assert await session.get(LoginSession, alice.session_id) is None
            statement = None
        elif variant == "expired":
            now = datetime.now(UTC)
            statement = (
                update(LoginSession)
                .where(LoginSession.id == alice.session_id)
                .values(
                    created_at=now - timedelta(hours=2),
                    last_activity_at=now - timedelta(hours=2),
                    expires_at=now - timedelta(hours=1),
                )
            )
        else:
            statement = (
                update(LoginSession)
                .where(LoginSession.id == alice.session_id)
                .values(revoked_at=datetime.now(UTC))
            )
        if statement is not None:
            await session.execute(statement)
    assert (await alice.http.get(AUTH + "/sessions")).status_code == 401
    assert (await alice.http.get(RESOURCES)).status_code == 401
    assert (await alice.http.post(AUTH + "/activity", headers=alice.headers)).status_code == 401
    assert (await bob.http.get(AUTH + "/sessions")).status_code == 200


async def test_authorization_database_failure_is_sanitized(
    callers: tuple[httpx2.AsyncClient, Caller, Caller], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, alice, _ = callers

    async def fail(
        repository: AuthRepository, token: str, now: datetime, idle_cutoff: datetime
    ) -> tuple[User, LoginSession] | None:
        raise SQLAlchemyError("synthetic internal database detail")

    monkeypatch.setattr(AuthRepository, "current_user", fail)
    response = await alice.http.get(AUTH + "/sessions")
    assert (response.status_code, response.json()) == (
        503,
        {"detail": "Authentication unavailable"},
    )
    assert response.headers["cache-control"] == "no-store"
