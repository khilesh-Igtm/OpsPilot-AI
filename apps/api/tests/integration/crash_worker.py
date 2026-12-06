"""Synthetic subprocess for the disposable PostgreSQL crash tests."""

import asyncio
import sys
from os import environ
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import text

from app.adapters.checkpoint import CheckpointCipher, PostgresCheckpoint
from app.adapters.demo import DemoProvider
from app.core.llm import generation_policy
from app.core.settings import Settings
from app.db.database import create_database
from app.db.ownership import OwnerScope
from app.repositories.runs import RunError, RunRepository
from app.schemas.llm import AssistantTurn, GenerationRequest, ToolTurnRequest
from app.services.demo_tools import demo_registry
from app.services.llm import LLMService
from app.services.runs import RunService
from app.services.tool_runner import ToolRunner

KEY = bytes(range(32))
PROMPT = GenerationRequest(prompt="demo workflow")


class PauseAtBoundary(PostgresCheckpoint):
    starts = 0

    async def begin_node(self) -> None:
        self.starts += 1
        if self.starts == 3:
            print("SAFE_BOUNDARY", flush=True)
            await asyncio.Future[None]()
        await super().begin_node()


class CrashProvider(DemoProvider):
    def __init__(self, mode: str) -> None:
        self.mode = mode
        self.first = True

    async def generate_tool_turn(self, request: ToolTurnRequest) -> AssistantTurn:
        if self.mode == "inflight":
            print("IN_FLIGHT", flush=True)
            await asyncio.Future[None]()
        if self.mode == "recover" and self.first:
            self.first = False
            (batch,) = request.history
            (completed,) = batch.results
            if completed.output != {"value": 42}:
                raise ValueError("Unexpected restored evidence")
        return await super().generate_tool_turn(request)


async def run(mode: str, owner_id: UUID, run_id: UUID) -> None:
    settings = Settings(
        database_url=SecretStr(environ["OPSPILOT_TEST_DATABASE_URL"]),
        gemini_timeout_seconds=30,
        gemini_api_key=None,
        gemini_model=None,
    )
    url = settings.postgres_url()
    if (
        url is None
        or url.query
        or (url.host, url.port, url.database, url.username)
        != ("db-test", 5432, "opspilot_test", "opspilot_test")
    ):
        raise SystemExit("Crash worker requires the dedicated test database.")
    database = create_database(settings)
    assert database is not None
    try:
        async with database.sessions() as session:
            marker = await session.scalar(
                text(
                    "SELECT shobj_description(oid, 'pg_database') "
                    "FROM pg_database WHERE datname = current_database()"
                )
            )
            if marker != "OpsPilot disposable integration database":
                raise SystemExit("Crash worker requires the disposable database marker.")
        repo = RunRepository(database)
        cipher = CheckpointCipher(KEY)
        scope = OwnerScope(owner_id)
        worker = LLMService(
            CrashProvider(mode),
            generation_policy(settings),
            tool_runner=ToolRunner(demo_registry(), max_output_tokens=512),
            mode="demo",
        )
        if mode in {"safe", "inflight"}:
            claim = await repo.claim(scope, run_id, "demo", 30)
            saver = PauseAtBoundary if mode == "safe" else PostgresCheckpoint
            await worker.run_workflow(owner_id, PROMPT, checkpoint=saver(repo, claim, cipher))
        else:
            service = RunService(repo, cipher, 3600)
            try:
                result = await service.resume(scope, run_id, worker, 30)
            except RunError as error:
                assert mode == "ambiguous" and error.code == "run_terminal"
                assert (await service.read(scope, run_id)).status == "uncertain"
                print("REFUSED_AMBIGUOUS", flush=True)
            else:
                assert mode == "recover" and result.result is not None
                assert result.result.text == "[demo] 126"
                assert result.result.tools_executed == ("calculate", "calculate")
                print("RESTORED", flush=True)
    finally:
        await database.engine.dispose()


if __name__ == "__main__":
    _, mode, owner, run_id = sys.argv
    asyncio.run(run(mode, UUID(owner), UUID(run_id)))
