from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.db.database import Database
from app.main import app


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (OperationalError("SELECT 1", None, Exception("synthetic-secret")), "unavailable"),
        (TimeoutError(), "timeout"),
    ],
)
def test_database_failure_is_safe_and_health_stays_live(
    monkeypatch: pytest.MonkeyPatch, failure: Exception, expected: str
) -> None:
    async def reject_connection(_database: Database) -> None:
        raise failure

    monkeypatch.setenv("OPSPILOT_DATABASE_URL", "postgresql+psycopg://tester@db/testdb")
    monkeypatch.setattr(Database, "check_connectivity", reject_connection)
    with TestClient(app) as client:
        readiness = client.get("/ready")
        liveness = client.get("/health")

    assert readiness.status_code == 503
    assert readiness.json() == {"status": expected}
    assert readiness.headers["Cache-Control"] == "no-store"
    assert liveness.status_code == 200
    assert liveness.json() == {"status": "ok"}


def test_readiness_when_database_is_unconfigured(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OPSPILOT_DATABASE_URL", raising=False)

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/ready").status_code == 503
