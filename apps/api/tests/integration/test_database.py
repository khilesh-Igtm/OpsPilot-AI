import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import AsyncAdaptedQueuePool
from starlette.requests import Request

from app.core.settings import Settings
from app.db.database import Database, create_database, get_db_session
from app.main import app
from app.repositories.users import UserProfile, UserRepository

pytestmark = pytest.mark.postgres


def test_ready_when_postgres_is_reachable(migrated_database: None) -> None:
    with TestClient(app) as client:
        response = client.get("/ready")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.anyio
async def test_session_dependency_releases_connection_and_rolls_back(database: Database) -> None:
    app.state.database = database
    request = Request({"type": "http", "app": app})
    first = get_db_session(request)
    second = get_db_session(request)
    pool = database.engine.sync_engine.pool
    assert isinstance(pool, AsyncAdaptedQueuePool)
    try:
        session = await anext(first)
        other_session = await anext(second)
        assert session is not other_session

        repository = UserRepository(session)
        await repository.create(
            google_sub="uncommitted", profile=UserProfile("transient@example.test", False)
        )
        assert pool.checkedout() == 1
        await first.aclose()
        assert pool.checkedout() == 0
        assert await UserRepository(other_session).get_by_google_sub("uncommitted") is None
    finally:
        await first.aclose()
        await second.aclose()
        del app.state.database

    assert pool.checkedout() == 0
    await database.check_connectivity()
    assert pool.checkedout() == 0


@pytest.mark.anyio
async def test_readiness_deadline_bounds_pool_checkout(
    postgres_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPSPILOT_DB_POOL_SIZE", "1")
    monkeypatch.setenv("OPSPILOT_DB_MAX_OVERFLOW", "0")
    monkeypatch.setenv("OPSPILOT_DB_READINESS_TIMEOUT_SECONDS", "0.25")
    database = create_database(Settings())
    assert database is not None

    try:
        async with database.engine.connect():
            with pytest.raises(TimeoutError):
                await database.check_connectivity()
        await database.check_connectivity()
    finally:
        await database.engine.dispose()
