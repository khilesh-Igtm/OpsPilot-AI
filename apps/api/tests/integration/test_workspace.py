import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from re import fullmatch
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx2
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select, update

from app.adapters.calendar import GoogleCalendar
from app.adapters.gmail import GoogleGmail
from app.adapters.google_workspace import (
    SCOPES,
    Capability,
    TokenSet,
    WorkspaceAuthorization,
    WorkspaceError,
)
from app.api.auth import router as auth_router
from app.api.calendar import router as calendar_router
from app.api.gmail import router as gmail_router
from app.api.workspace import router
from app.core.settings import Settings
from app.db.database import Database
from app.db.ownership import OwnerScope
from app.models import WorkspaceConsent, WorkspaceGrant
from app.repositories.workspace import WorkspaceRepository
from app.services.calendar import CalendarService
from app.services.gmail import GmailService
from app.services.workspace import WorkspaceCipher, WorkspaceService
from tests.integration.test_authorization import Caller, add_caller
from tests.oidc_fixture import ORIGIN, FakeGoogle

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]
BASE = "/api/connections/google"
GMAIL = "/api/v1/gmail/workflows"
CALENDAR = "/api/v1/calendar/workflows"


class Provider:
    def __init__(self) -> None:
        self.subject = "alice-workspace"
        self.scopes = frozenset((SCOPES["gmail"],))
        self.refresh_secret: SecretStr | None = SecretStr("synthetic-refresh")
        self.revoke_failure = False
        self.refresh_failure = False
        self.refresh_unavailable = False
        self.exchanges = 0
        self.refreshes = 0
        self.revocations = 0
        self.gmail_reads = 0
        self.refresh_started = asyncio.Event()
        self.refresh_gate: asyncio.Event | None = None

    def authorization_url(
        self,
        state: str,
        nonce: str,
        verifier: str,
        capability: Capability,
    ) -> str:
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({"state": state})

    async def exchange(self, code: str, nonce: str, verifier: str) -> WorkspaceAuthorization:
        self.exchanges += 1
        assert len(nonce) == len(verifier) == 43
        assert code == "synthetic-code"
        return WorkspaceAuthorization(
            self.subject,
            TokenSet(SecretStr("synthetic-access"), self.refresh_secret, 3600, self.scopes),
        )

    async def refresh(self, refresh_token: SecretStr) -> TokenSet:
        self.refreshes += 1
        self.refresh_started.set()
        assert refresh_token.get_secret_value() == "synthetic-refresh"
        if self.refresh_gate:
            await self.refresh_gate.wait()
        if self.refresh_failure:
            raise WorkspaceError("reconnect")
        if self.refresh_unavailable:
            raise WorkspaceError("unavailable")
        return TokenSet(SecretStr("synthetic-renewed"), None, 3600, None)

    async def revoke(self, refresh_token: SecretStr) -> None:
        self.revocations += 1
        assert refresh_token.get_secret_value() == "synthetic-refresh"
        if self.revoke_failure:
            raise WorkspaceError("unavailable")


@pytest.fixture
async def workspace(
    database: Database,
) -> AsyncIterator[tuple[Caller, Caller, Provider, WorkspaceService]]:
    api = FastAPI()
    api.include_router(router)
    api.include_router(auth_router)
    api.include_router(gmail_router)
    api.include_router(calendar_router)
    api.state.database = database
    api.state.google = FakeGoogle().provider()
    api.state.settings = Settings(
        frontend_url=ORIGIN,
        auth_local_development=True,
        session_cookie_secure=False,
        gmail_agent_enabled=True,
        calendar_agent_enabled=True,
    )
    provider = Provider()
    service = WorkspaceService(
        WorkspaceRepository(database), provider, WorkspaceCipher(bytes(range(32)))
    )
    api.state.workspace = service
    transport = httpx2.ASGITransport(app=api)

    def gmail_response(request: httpx2.Request) -> httpx2.Response:
        provider.gmail_reads += 1
        assert request.headers["authorization"] == "Bearer synthetic-renewed"
        if request.url.host == "calendarmcp.googleapis.com":
            return httpx2.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {
                        "structuredContent": {
                            "events": [
                                {
                                    "id": "test-event",
                                    "summary": "Synthetic meeting",
                                    "start": {"dateTime": "2090-03-08T10:00:00Z"},
                                    "end": {"dateTime": "2090-03-08T11:00:00Z"},
                                }
                            ],
                        }
                    },
                },
            )
        data = {
            "id": "synthetic-thread",
            "messages": [
                {
                    "id": "synthetic-message",
                    "subject": "Synthetic proposal",
                    "plaintextBody": "Synthetic mailbox evidence",
                    "internalDate": "1767225600000",
                }
            ],
        }
        return httpx2.Response(
            200, json={"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": data}}
        )

    async with (
        httpx2.AsyncClient(transport=httpx2.MockTransport(gmail_response)) as gmail,
        httpx2.AsyncClient(transport=transport, base_url=ORIGIN) as first,
        httpx2.AsyncClient(transport=transport, base_url=ORIGIN) as second,
    ):
        api.state.gmail = GmailService(GoogleGmail(gmail), service, 72)
        api.state.calendar = CalendarService(GoogleCalendar(gmail), service, GoogleGmail(gmail))
        assert (await first.get(BASE)).status_code == 401
        assert (await first.post(BASE + "/authorize/gmail")).status_code == 401
        assert (await first.post(GMAIL, json={"action": "unread"})).status_code == 401
        assert (await first.post(CALENDAR, json={"action": "day"})).status_code == 401
        one = await add_caller(database, first, "alice-workspace")
        two = await add_caller(database, second, "bob-workspace")
        yield one, two, provider, service


async def start(caller: Caller, capability: Capability) -> str:
    response = await caller.http.post(BASE + "/authorize/" + capability, headers=caller.headers)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    url = response.json()["url"]
    assert isinstance(url, str)
    return parse_qs(urlsplit(url).query)["state"][0]


async def callback(caller: Caller, state: str, **params: str) -> str:
    response = await caller.http.get(BASE + "/callback", params={"state": state, **params})
    assert response.status_code == 303
    assert response.headers["cache-control"] == "no-store"
    assert "set-cookie" not in response.headers
    return response.headers["location"]


async def test_calendar_upgrade_preserves_existing_grants_and_enforces_owner(
    workspace: tuple[Caller, Caller, Provider, WorkspaceService],
) -> None:
    alice, bob, provider, service = workspace
    upgrades: tuple[Capability, ...] = ("calendar", "gmail_readonly", "calendar_events")
    for capability in upgrades:
        if capability == "calendar_events":
            state = await start(alice, capability)
            assert (await callback(alice, state, code="synthetic-code")).endswith(
                "workspace=insufficient"
            )
        provider.scopes = (
            frozenset({SCOPES[capability]})
            if capability == "calendar"
            else provider.scopes | {SCOPES[capability]}
        )
        state = await start(alice, capability)
        assert (await callback(alice, state, code="synthetic-code")).endswith("workspace=connected")
    status = (await alice.http.get(BASE)).json()
    assert status["calendar_events"] is status["calendar"] is status["gmail_readonly"] is True
    command = {"action": "day", "day": "2090-03-08", "zone": "UTC"}
    assert (await alice.http.post(CALENDAR, json=command)).status_code == 403
    assert (await bob.http.post(CALENDAR, json=command, headers=bob.headers)).status_code == 409
    response = await alice.http.post(CALENDAR, json=command, headers=alice.headers)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert fullmatch(r"workspace;dur=\d+\.\d", response.headers["server-timing"])
    assert response.json()["events"][0]["id"] == "test-event"
    assert "synthetic-renewed" not in response.text
    await service.disconnect(OwnerScope(alice.user_id))
    assert (await alice.http.post(CALENDAR, json=command, headers=alice.headers)).status_code == 409


async def test_readonly_upgrade_preserves_calendar_and_scopes_gmail_to_owner(
    workspace: tuple[Caller, Caller, Provider, WorkspaceService],
) -> None:
    alice, bob, provider, service = workspace
    calendar, metadata, readonly = SCOPES["calendar"], SCOPES["gmail"], SCOPES["gmail_readonly"]
    provider.scopes = frozenset({calendar})
    assert (await callback(alice, await start(alice, "calendar"), code="synthetic-code")).endswith(
        "workspace=connected"
    )
    provider.scopes = frozenset({calendar, metadata})
    assert (await callback(alice, await start(alice, "gmail"), code="synthetic-code")).endswith(
        "workspace=connected"
    )
    command = {"action": "thread", "target": "synthetic-thread"}
    assert (await alice.http.post(GMAIL, json=command, headers=alice.headers)).status_code == 403
    provider.scopes = frozenset({readonly})
    assert (
        await callback(alice, await start(alice, "gmail_readonly"), code="synthetic-code")
    ).endswith("workspace=insufficient")
    provider.scopes = frozenset({calendar, readonly})
    state = await start(alice, "gmail_readonly")
    assert (await callback(bob, state, code="synthetic-code")).endswith("workspace=invalid")
    assert (await callback(alice, state, code="synthetic-code")).endswith("workspace=connected")
    status = (await alice.http.get(BASE)).json()
    assert status["gmail_readonly"] is status["calendar"] is status["gmail"] is True

    assert (await alice.http.post(GMAIL, json=command)).status_code == 403
    assert (
        await alice.http.post(
            GMAIL, json=command, headers=alice.headers | {"origin": "https://other.test"}
        )
    ).status_code == 403
    assert (
        await bob.http.post(
            GMAIL, json=command, headers=bob.headers | {"x-user-id": str(alice.user_id)}
        )
    ).status_code == 409
    assert provider.gmail_reads == 0
    response = await alice.http.post(GMAIL, json=command, headers=alice.headers)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert fullmatch(r"workspace;dur=\d+\.\d", response.headers["server-timing"])
    assert response.json()["items"][0]["excerpt"] == "Synthetic mailbox evidence"
    assert "synthetic-renewed" not in response.text
    assert provider.gmail_reads == 1
    await service.disconnect(OwnerScope(alice.user_id))
    assert (await alice.http.post(GMAIL, json=command, headers=alice.headers)).status_code == 409
    assert provider.gmail_reads == 1


async def test_incremental_consent_permissions_owner_and_replay(
    database: Database,
    workspace: tuple[Caller, Caller, Provider, WorkspaceService],
) -> None:
    alice, bob, provider, service = workspace
    assert (await alice.http.post(BASE + "/authorize/gmail")).status_code == 403
    assert (
        await alice.http.delete(BASE, headers=alice.headers | {"origin": "https://foreign.test"})
    ).status_code == 403
    provider.scopes |= {SCOPES["gmail_send"], "https://www.googleapis.com/auth/userinfo.email"}
    state = await start(alice, "gmail")
    assert (await callback(bob, state, code="synthetic-code")).endswith("workspace=invalid")
    assert (await callback(alice, state, code="synthetic-code")).endswith("workspace=connected")
    assert (await callback(alice, state, code="synthetic-code")).endswith("workspace=invalid")
    assert provider.exchanges == 1
    scope = OwnerScope(alice.user_id)
    with pytest.raises(WorkspaceError, match="insufficient"):
        await service.access_token(scope, "calendar")
    token = await service.access_token(scope, "gmail")
    assert token.get_secret_value() == "synthetic-access"
    assert (await alice.http.get(BASE)).json()["gmail_send"] is False
    assert (await bob.http.get(BASE)).json()["gmail"] is False

    state = await start(alice, "calendar")
    assert (await callback(alice, state, code="synthetic-code")).endswith("workspace=insufficient")
    assert (await alice.http.get(BASE)).json() == {
        "status": "connected",
        "gmail": True,
        "calendar": False,
        "gmail_readonly": False,
        "gmail_agent_enabled": True,
        "calendar_events": False,
        "calendar_agent_enabled": True,
        "gmail_send": False,
        "calendar_write": False,
        "approvals_enabled": False,
    }
    provider.scopes = frozenset({SCOPES["gmail"], SCOPES["calendar"]})
    provider.refresh_secret = None
    state = await start(alice, "calendar")
    assert (await callback(alice, state, code="synthetic-code")).endswith("workspace=reconnect")
    provider.refresh_secret = SecretStr("synthetic-refresh")
    state = await start(alice, "calendar")
    assert (await callback(alice, state, code="synthetic-code")).endswith("workspace=connected")
    response = await alice.http.get(BASE)
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "status": "connected",
        "gmail": True,
        "calendar": True,
        "gmail_readonly": False,
        "gmail_agent_enabled": True,
        "calendar_events": False,
        "calendar_agent_enabled": True,
        "gmail_send": False,
        "calendar_write": False,
        "approvals_enabled": False,
    }
    assert "synthetic-access" not in response.text and "synthetic-refresh" not in response.text
    async with database.sessions() as session:
        encrypted = await session.scalar(
            select(WorkspaceGrant.ciphertext).where(WorkspaceGrant.owner_id == alice.user_id)
        )
    assert encrypted and b"synthetic-" not in encrypted


async def test_denied_expired_and_mismatched_google_consents(
    database: Database,
    workspace: tuple[Caller, Caller, Provider, WorkspaceService],
) -> None:
    alice, _, provider, _ = workspace
    state = await start(alice, "gmail")
    assert (await callback(alice, state, error="access_denied")).endswith("workspace=denied")
    assert (await callback(alice, state, code="synthetic-code")).endswith("workspace=invalid")
    state = await start(alice, "gmail")
    async with database.sessions.begin() as session:
        await session.execute(
            update(WorkspaceConsent).values(
                expires_at=datetime.now(UTC) - timedelta(seconds=1),
            )
        )
    assert (await callback(alice, state, code="synthetic-code")).endswith("workspace=invalid")
    assert provider.exchanges == 0
    provider.subject = "another-google-account"
    state = await start(alice, "gmail")
    assert (await callback(alice, state, code="synthetic-code")).endswith(
        "workspace=account_mismatch"
    )
    assert (await alice.http.get(BASE)).json()["status"] == "disconnected"


async def expire(database: Database) -> None:
    async with database.sessions.begin() as session:
        await session.execute(
            update(WorkspaceGrant).values(
                expires_at=datetime.now(UTC) - timedelta(seconds=1),
            )
        )


async def test_refresh_serializes_refresh_and_disconnect_retries_revocation(
    database: Database,
    workspace: tuple[Caller, Caller, Provider, WorkspaceService],
) -> None:
    alice, bob, provider, service = workspace
    assert (await callback(alice, await start(alice, "gmail"), code="synthetic-code")).endswith(
        "workspace=connected"
    )
    await expire(database)
    provider.refresh_gate = asyncio.Event()
    scope = OwnerScope(alice.user_id)
    task = asyncio.create_task(service.access_token(scope, "gmail"))
    try:
        await asyncio.wait_for(provider.refresh_started.wait(), 5)
        with pytest.raises(WorkspaceError, match="busy"):
            await service.access_token(scope, "gmail")
        assert (await alice.http.delete(BASE, headers=alice.headers)).status_code == 409
        assert (
            await alice.http.post(BASE + "/authorize/calendar", headers=alice.headers)
        ).status_code == 409
    finally:
        provider.refresh_gate.set()
        renewed = await asyncio.wait_for(task, 5)
    assert renewed.get_secret_value() == "synthetic-renewed" and provider.refreshes == 1
    state = await start(alice, "calendar")
    assert (await bob.http.delete(BASE, headers=bob.headers)).status_code == 204
    assert provider.revocations == 0
    provider.revoke_failure = True
    assert (await alice.http.delete(BASE, headers=alice.headers)).status_code == 503
    assert (await alice.http.get(BASE)).json()["status"] == "revoking"
    with pytest.raises(WorkspaceError, match="reconnect"):
        await service.access_token(scope, "gmail")
    provider.revoke_failure = False
    assert (await alice.http.delete(BASE, headers=alice.headers)).status_code == 204
    assert (await alice.http.delete(BASE, headers=alice.headers)).status_code == 204
    assert provider.revocations == 2
    assert (await callback(alice, state, code="synthetic-code")).endswith("workspace=invalid")
    assert (await alice.http.get(BASE)).json()["status"] == "disconnected"


async def test_invalid_refresh_requires_user_to_reconnect(
    database: Database,
    workspace: tuple[Caller, Caller, Provider, WorkspaceService],
) -> None:
    alice, _, provider, service = workspace
    await callback(alice, await start(alice, "gmail"), code="synthetic-code")
    await expire(database)
    provider.refresh_failure = True
    with pytest.raises(WorkspaceError, match="reconnect"):
        await service.access_token(OwnerScope(alice.user_id), "gmail")
    assert (await alice.http.get(BASE)).json()["status"] == "reconnect"
    provider.refresh_failure = False
    assert (await callback(alice, await start(alice, "gmail"), code="synthetic-code")).endswith(
        "workspace=connected"
    )


async def test_status_rechecks_project_wide_revocation_before_local_expiry(
    database: Database,
    workspace: tuple[Caller, Caller, Provider, WorkspaceService],
    caplog: pytest.LogCaptureFixture,
) -> None:
    alice, _, provider, service = workspace
    assert (await callback(alice, await start(alice, "gmail"), code="synthetic-code")).endswith(
        "workspace=connected"
    )
    provider.scopes = frozenset({SCOPES["gmail"], SCOPES["calendar"]})
    assert (await callback(alice, await start(alice, "calendar"), code="synthetic-code")).endswith(
        "workspace=connected"
    )
    async with database.sessions() as session:
        expiry = await session.scalar(select(WorkspaceGrant.expires_at))
    assert expiry and expiry > datetime.now(UTC) + timedelta(minutes=1)

    provider.refresh_unavailable = True
    unavailable = await alice.http.get(BASE)
    assert unavailable.status_code == 503
    assert unavailable.json() == {"detail": {"code": "unavailable"}}
    provider.refresh_unavailable = False
    provider.refresh_failure = True
    result = await alice.http.get(BASE)
    assert result.status_code == 200
    assert result.json() == {
        "status": "reconnect",
        "gmail": False,
        "calendar": False,
        "gmail_readonly": False,
        "gmail_agent_enabled": True,
        "calendar_events": False,
        "calendar_agent_enabled": True,
        "gmail_send": False,
        "calendar_write": False,
        "approvals_enabled": False,
    }
    assert (await alice.http.get("/api/auth/me")).status_code == 200
    for capability in ("gmail", "calendar"):
        with pytest.raises(WorkspaceError, match="reconnect"):
            await service.access_token(OwnerScope(alice.user_id), capability)
    async with database.sessions() as session:
        assert await session.scalar(select(WorkspaceGrant.ciphertext)) is None
    for secret in ("synthetic-access", "synthetic-refresh", "synthetic-renewed"):
        assert secret not in (unavailable.text + result.text + caplog.text)


async def test_expired_refresh_claim_cannot_overwrite_reconnected_grant(
    database: Database,
    workspace: tuple[Caller, Caller, Provider, WorkspaceService],
) -> None:
    alice, _, provider, service = workspace
    scope = OwnerScope(alice.user_id)
    assert (await callback(alice, await start(alice, "gmail"), code="synthetic-code")).endswith(
        "workspace=connected"
    )
    await expire(database)
    gate = asyncio.Event()
    provider.refresh_gate = gate
    stale = asyncio.create_task(service.access_token(scope, "gmail"))
    try:
        await asyncio.wait_for(provider.refresh_started.wait(), 5)
        async with database.sessions.begin() as session:
            await session.execute(
                update(WorkspaceGrant)
                .where(scope.owns(WorkspaceGrant.owner_id))
                .values(lease_until=datetime.now(UTC) - timedelta(seconds=1))
            )
        assert (await alice.http.delete(BASE, headers=alice.headers)).status_code == 204
        assert (await callback(alice, await start(alice, "gmail"), code="synthetic-code")).endswith(
            "workspace=connected"
        )
    finally:
        gate.set()
        with pytest.raises(WorkspaceError, match="^busy$"):
            await asyncio.wait_for(stale, 5)
    assert (await service.access_token(scope, "gmail")).get_secret_value() == "synthetic-access"
