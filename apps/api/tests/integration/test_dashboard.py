from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx2
import pytest
from fastapi import FastAPI

from app.api.dashboard import router
from app.core.settings import Settings
from app.db.database import Database
from app.models import Approval, ApprovalAudit, WorkspaceActivity
from tests.integration.test_authorization import add_caller
from tests.oidc_fixture import ORIGIN, FakeGoogle

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]
BASE = "/api/v1/dashboard"


async def test_history_filters_paginates_and_scopes_audit_and_detail(database: Database) -> None:
    app = FastAPI()
    app.include_router(router)
    app.state.database = database
    app.state.google = FakeGoogle().provider()
    app.state.settings = Settings(
        frontend_url=ORIGIN, auth_local_development=True, session_cookie_secure=False
    )
    transport = httpx2.ASGITransport(app=app)
    async with (
        httpx2.AsyncClient(transport=transport, base_url=ORIGIN) as alice_http,
        httpx2.AsyncClient(transport=transport, base_url=ORIGIN) as bob_http,
    ):
        assert (await alice_http.get(BASE)).status_code == 401
        alice = await add_caller(database, alice_http, "dashboard-alice")
        bob = await add_caller(database, bob_http, "dashboard-bob")
        now = datetime.now(UTC)
        execution_id, approval_id = uuid4(), uuid4()
        async with database.sessions.begin() as session:
            for owner, identifier in ((alice.user_id, execution_id), (bob.user_id, uuid4())):
                session.add(
                    WorkspaceActivity(
                        id=identifier,
                        owner_id=owner,
                        workflow="gmail_unread",
                        status="succeeded",
                        created_at=now,
                        duration_ms=27,
                        tools=[{"name": "gmail_search", "status": "completed"}],
                    )
                )
            session.add(
                Approval(
                    id=approval_id,
                    owner_id=alice.user_id,
                    run_id=uuid4(),
                    service="gmail",
                    kind="gmail_send",
                    mode="demo",
                    status="pending",
                    version=1,
                    grant_version=1,
                    digest="a" * 64,
                    payload=b"secret fixture payload",
                    created_at=now - timedelta(seconds=1),
                    updated_at=now,
                    expires_at=now + timedelta(minutes=5),
                )
            )
            await session.flush()
            session.add(
                ApprovalAudit(
                    id=uuid4(),
                    approval_id=approval_id,
                    event="submitted",
                    version=1,
                    created_at=now,
                )
            )
        overview = (await alice_http.get(BASE)).json()
        assert (
            overview["retained_executions"],
            overview["pending_approvals"],
            overview["completed"],
        ) == (2, 1, 1)
        page = await alice_http.get(f"{BASE}/executions?limit=1")
        assert page.headers["Cache-Control"] == "no-store"
        assert page.json()["next_offset"] == 1
        assert (await alice_http.get(f"{BASE}/executions?offset=1&limit=1")).json()["items"][0][
            "id"
        ] == str(approval_id)
        assert (await alice_http.get(f"{BASE}/executions?source=approval&status=failed")).json()[
            "items"
        ] == []
        detail = await alice_http.get(f"{BASE}/executions/workspace/{execution_id}")
        assert detail.json()["tools"] == [{"name": "gmail_search", "status": "completed"}]
        assert (
            await bob_http.get(f"{BASE}/executions/workspace/{execution_id}")
        ).status_code == 404
        audit = await alice_http.get(f"{BASE}/audit")
        assert {row["event"] for row in audit.json()["items"]} == {"submitted", "succeeded"}
        assert "submitted" not in (await bob_http.get(f"{BASE}/audit")).text
        assert (
            "secret fixture payload"
            not in (await alice_http.get(f"{BASE}/executions/approval/{approval_id}")).text
        )
