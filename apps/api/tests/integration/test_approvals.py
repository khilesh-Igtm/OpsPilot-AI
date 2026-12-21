import asyncio
import sys
from datetime import UTC, datetime, timedelta
from subprocess import DEVNULL, PIPE
from uuid import UUID

import httpx2
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select, update

from app.adapters.checkpoint import CheckpointCipher
from app.adapters.google_workspace import Capability
from app.api.approvals import router
from app.core.settings import Settings
from app.db.database import Database
from app.db.ownership import OwnerScope
from app.models import Approval, ApprovalAudit, User, WorkspaceGrant
from app.repositories.approvals import ApprovalError, ApprovalRepository
from app.schemas.approvals import (
    Action,
    ApprovalDecision,
    ApprovalView,
    ApprovedPayload,
    Mail,
    Meeting,
)
from app.services.approvals import ApprovalService
from tests.integration.test_authorization import add_caller
from tests.oidc_fixture import ORIGIN, FakeGoogle

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]
CIPHER = CheckpointCipher(b"T" * 32)
EMAIL = "owner@example.test"
RECIPIENT = "recipient@example.test"
MAIL = Mail(kind="gmail_send", to=[RECIPIENT], subject="Synthetic subject", body="Synthetic body")
MEETING = Meeting(
    kind="calendar_create",
    title="Synthetic invitation",
    zone="UTC",
    notifications="all",
    start=datetime(2090, 1, 1, 10, tzinfo=UTC),
    end=datetime(2090, 1, 1, 11, tzinfo=UTC),
)
ROUTE = "/api/v1/approvals"


class WorkspaceFixture:
    async def access_token(self, scope: OwnerScope, capability: Capability) -> SecretStr:
        return SecretStr("synthetic-token")


class Provider:
    def __init__(self) -> None:
        self.writes = 0
        self.lookup = False

    async def preview(self, token: SecretStr, action: Action) -> ApprovedPayload:
        return ApprovedPayload(action=action)

    async def availability(self, token: SecretStr, payload: ApprovedPayload) -> None:
        return

    async def dispatch(self, token: SecretStr, id: UUID, payload: ApprovedPayload) -> None:
        self.writes += 1

    async def reconcile(self, token: SecretStr, id: UUID, payload: ApprovedPayload) -> bool:
        return self.lookup


def service(database: Database, provider: Provider, *, demo: bool = True) -> ApprovalService:
    return ApprovalService(
        ApprovalRepository(database),
        CIPHER,
        WorkspaceFixture(),
        provider,
        demo=demo,
        live_email=EMAIL,
        live_recipient=RECIPIENT,
    )


async def owner(database: Database, subject: str) -> OwnerScope:
    async with database.sessions.begin() as db:
        user = User(google_sub=subject, email=EMAIL, email_verified=True)
        db.add(user)
        await db.flush()
        db.add(
            WorkspaceGrant(
                owner_id=user.id,
                version=1,
                status="connected",
                gmail=True,
                calendar=True,
                gmail_readonly=True,
                gmail_send=True,
                calendar_events=True,
                calendar_write=True,
            )
        )
    return OwnerScope(user.id)


def approve(row: ApprovalView) -> ApprovalDecision:
    return ApprovalDecision(
        decision="approve", version=row.version, digest=row.digest, confirm=True
    )


async def test_separate_approval_edit_replay_concurrency_and_owner(database: Database) -> None:
    first, second = await owner(database, "first"), await owner(database, "second")
    provider = Provider()
    initial = service(database, provider)
    mail, calendar = await initial.create(first, EMAIL, [MAIL, MEETING])
    assert mail.run_id == calendar.run_id and mail.id != calendar.id
    fresh = service(database, provider)
    with pytest.raises(ApprovalError, match="not_found"):
        await fresh.decide(second, EMAIL, mail.id, approve(mail))
    responses = await asyncio.gather(
        *(
            service(database, provider).decide(first, EMAIL, mail.id, approve(mail))
            for _ in range(2)
        )
    )
    assert {response.status for response in responses} <= {"checking", "dispatching", "succeeded"}
    assert (await fresh.decide(first, EMAIL, mail.id, approve(mail))).status == "succeeded"
    assert provider.writes == 0
    pending = {row.id: row for row in await fresh.list_owned(first, EMAIL)}[calendar.id]
    assert pending.status == "pending"
    edited = await fresh.decide(
        first,
        EMAIL,
        calendar.id,
        ApprovalDecision(
            decision="edit",
            version=pending.version,
            digest=pending.digest,
            action=MEETING.model_copy(update={"title": "Edited synthetic invitation"}),
        ),
    )
    assert edited.version == 2 and edited.digest != pending.digest
    with pytest.raises(ApprovalError, match="approval_changed"):
        await fresh.decide(first, EMAIL, calendar.id, approve(pending))
    final = await fresh.decide(
        first,
        EMAIL,
        calendar.id,
        ApprovalDecision(decision="reject", version=edited.version, digest=edited.digest),
    )
    assert final.status == "rejected" and final.payload is None
    async with database.sessions() as db:
        events = await db.scalars(
            select(ApprovalAudit.event).where(ApprovalAudit.approval_id == mail.id)
        )
        assert sorted(events) == ["approved", "dispatching", "submitted", "succeeded"]


async def test_approval_expiry_and_tampered_ciphertext(database: Database) -> None:
    scope = await owner(database, "expiry")
    provider = Provider()
    approvals = service(database, provider)
    (expired,) = await approvals.create(scope, EMAIL, [MAIL])
    (tampered,) = await approvals.create(scope, EMAIL, [MAIL])
    async with database.sessions.begin() as db:
        await db.execute(
            update(Approval)
            .where(Approval.id == expired.id)
            .values(
                expires_at=func.clock_timestamp() - timedelta(seconds=1),
            )
        )
        row = await db.get(Approval, tampered.id)
        assert row is not None and row.payload is not None and b"Synthetic body" not in row.payload
        row.payload = row.payload[:-1] + bytes([row.payload[-1] ^ 1])
    result = await approvals.decide(scope, EMAIL, expired.id, approve(expired))
    assert result.status == "expired" and result.payload is None
    result = await approvals.decide(scope, EMAIL, tampered.id, approve(tampered))
    assert result.status == "failed" and result.reason == "invalid_payload"
    assert provider.writes == 0


async def test_real_process_crash_after_provider_success_reconciles_without_replay(
    database: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.services.approvals.rest_available", lambda: True)
    scope = await owner(database, "crash")
    provider = Provider()
    running = service(database, provider, demo=False)
    (row,) = await running.create(scope, EMAIL, [MAIL])
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "tests.integration.approval_crash_worker",
        str(scope.user_id),
        str(row.id),
        row.digest,
        stdout=PIPE,
        stderr=DEVNULL,
    )
    try:
        assert child.stdout is not None
        assert (
            await asyncio.wait_for(child.stdout.readline(), 30)
        ).strip() == b"PROVIDER_COMMITTED"
        async with database.sessions() as db:
            claimed = await db.get(Approval, row.id)
            assert claimed is not None and claimed.status == "dispatching"
    finally:
        if child.returncode is None:
            child.kill()
            await asyncio.wait_for(child.wait(), 5)
    async with database.sessions.begin() as db:
        await db.execute(
            update(Approval)
            .where(Approval.id == row.id)
            .values(lease_until=func.clock_timestamp() - timedelta(seconds=1))
        )
    fresh = service(database, provider, demo=False)
    assert (await fresh.decide(scope, EMAIL, row.id, approve(row))).status == "uncertain"
    reconcile = ApprovalDecision(decision="reconcile", version=row.version, digest=row.digest)
    assert (await fresh.decide(scope, EMAIL, row.id, reconcile)).status == "uncertain"
    provider.lookup = True
    assert (await fresh.decide(scope, EMAIL, row.id, reconcile)).status == "succeeded"
    assert provider.writes == 0


async def test_api_rejects_untrusted_origin_and_cross_user(database: Database) -> None:
    api = FastAPI()
    api.include_router(router)
    api.state.database = database
    api.state.google = FakeGoogle().provider()
    api.state.settings = Settings(
        frontend_url=ORIGIN, auth_local_development=True, session_cookie_secure=False
    )
    api.state.approvals = service(database, Provider())
    transport = httpx2.ASGITransport(app=api)
    async with (
        httpx2.AsyncClient(transport=transport, base_url=ORIGIN) as alice,
        httpx2.AsyncClient(transport=transport, base_url=ORIGIN) as bob,
    ):
        assert (await alice.get(ROUTE)).status_code == 401
        one = await add_caller(database, alice, "approval-alice")
        two = await add_caller(database, bob, "approval-bob")
        command = {"actions": [MAIL.model_dump(mode="json")]}
        assert (await alice.post(ROUTE, json=command)).status_code == 403
        assert (
            await alice.post(
                ROUTE, json=command, headers=one.headers | {"origin": "https://foreign.test"}
            )
        ).status_code == 403
        response = await alice.post(ROUTE, json=command, headers=one.headers)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        (public,) = response.json()
        path = f"{ROUTE}/{public['id']}/decision"
        decision = {
            "decision": "approve",
            "version": 1,
            "confirm": True,
            "digest": public["digest"],
        }
        assert (await bob.post(path, json=decision, headers=two.headers)).status_code == 404
        assert (await alice.post(path, json=decision, headers=one.headers)).json()[
            "status"
        ] == "succeeded"


async def test_rejection_winning_during_preflight_blocks_dispatch(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.services.approvals.rest_available", lambda: True)
    entered, release = asyncio.Event(), asyncio.Event()

    class Delayed(Provider):
        async def availability(self, token: SecretStr, payload: ApprovedPayload) -> None:
            entered.set()
            await release.wait()

    scope = await owner(database, "reject-live")
    provider = Delayed()
    (row,) = await service(database, provider, demo=False).create(scope, EMAIL, [MEETING])
    execution = asyncio.create_task(
        service(database, provider, demo=False).decide(scope, EMAIL, row.id, approve(row))
    )
    try:
        await asyncio.wait_for(entered.wait(), 5)
        rejected = await service(database, provider, demo=False).decide(
            scope, EMAIL, row.id, ApprovalDecision(decision="reject", version=1, digest=row.digest)
        )
        assert rejected.status == "rejected"
    finally:
        release.set()
        result = await execution
    assert result.status == "rejected" and provider.writes == 0
