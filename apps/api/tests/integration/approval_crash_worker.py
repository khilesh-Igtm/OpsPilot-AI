"""Fixture subprocess with a synthetic provider acknowledgement before termination."""

import asyncio
import sys
from os import environ
from unittest.mock import patch
from uuid import UUID

from pydantic import SecretStr

import app.services.approvals as approval_service
from app.core.settings import Settings
from app.db.database import create_database
from app.db.ownership import OwnerScope
from app.schemas.approvals import ApprovalDecision, ApprovedPayload
from tests.integration.test_approvals import EMAIL, Provider, service


class CrashProvider(Provider):
    async def dispatch(self, token: SecretStr, id: UUID, payload: ApprovedPayload) -> None:
        print("PROVIDER_COMMITTED", flush=True)
        await asyncio.Event().wait()


async def main() -> None:
    settings = Settings(database_url=SecretStr(environ["OPSPILOT_TEST_DATABASE_URL"]))
    database = create_database(settings)
    assert database is not None
    try:
        with patch.object(approval_service, "rest_available", return_value=True):
            await service(database, CrashProvider(), demo=False).decide(
                OwnerScope(UUID(sys.argv[1])),
                EMAIL,
                UUID(sys.argv[2]),
                ApprovalDecision(decision="approve", version=1, digest=sys.argv[3], confirm=True),
            )
    finally:
        await database.engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
