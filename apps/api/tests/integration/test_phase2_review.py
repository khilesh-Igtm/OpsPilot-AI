import asyncio
import sys
from asyncio.subprocess import DEVNULL, PIPE
from datetime import UTC, datetime, timedelta

import pytest
from langgraph.checkpoint.base import empty_checkpoint
from sqlalchemy import select, update
from sqlalchemy.pool import AsyncAdaptedQueuePool

from app.adapters.checkpoint import PostgresCheckpoint
from app.adapters.demo import DemoProvider
from app.core.settings import Settings
from app.db.database import Database
from app.db.ownership import OwnerScope
from app.models import WorkflowRun
from app.repositories.runs import RunError, RunRepository, delete_expired_runs
from app.schemas.llm import AssistantTurn, GenerationError, GenerationRequest, ToolTurnRequest
from app.services.demo_tools import CalculateArguments, CalculateResult, calculate
from app.services.runs import RunService
from tests.integration.test_runs import CIPHER, PROMPT, expire_claim, llm
from tests.integration.test_runs import owner as owner

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]


@pytest.mark.parametrize(
    ("mode", "ready", "recovery", "finished"),
    [
        ("safe", b"SAFE_BOUNDARY", "recover", b"RESTORED"),
        ("inflight", b"IN_FLIGHT", "ambiguous", b"REFUSED_AMBIGUOUS"),
    ],
)
async def test_subprocess_kill_and_fresh_worker(
    database: Database,
    owner: OwnerScope,
    mode: str,
    ready: bytes,
    recovery: str,
    finished: bytes,
) -> None:
    run = await RunService(RunRepository(database), CIPHER, 3600).create(owner, PROMPT, "demo")

    async def launch(action: str) -> asyncio.subprocess.Process:
        return await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "tests.integration.crash_worker",
            action,
            str(owner.user_id),
            str(run.id),
            stdout=PIPE,
            stderr=DEVNULL,
        )

    child = await launch(mode)
    try:
        assert child.stdout is not None
        assert (await asyncio.wait_for(child.stdout.readline(), 15)).strip() == ready
        assert child.returncode is None
    finally:
        if child.returncode is None:
            child.kill()
            await asyncio.wait_for(child.wait(), 5)
    assert child.returncode is not None and child.returncode != 0
    # Advance just the lease in the disposable DB while retaining the real saved boundary.
    await expire_claim(database, run.id)
    fresh = await launch(recovery)
    try:
        output, _ = await asyncio.wait_for(fresh.communicate(), 15)
        assert fresh.returncode == 0
        assert output.strip() == finished
    finally:
        if fresh.returncode is None:
            fresh.kill()
            await asyncio.wait_for(fresh.wait(), 5)


async def test_replaced_worker_cannot_write_checkpoint(
    database: Database,
    owner: OwnerScope,
) -> None:
    repo = RunRepository(database)
    run = await RunService(repo, CIPHER, 3600).create(owner, PROMPT, "demo")
    old = await repo.claim(owner, run.id, "demo", 60)
    saver = PostgresCheckpoint(repo, old, CIPHER)
    await expire_claim(database, run.id)
    new = await repo.claim(owner, run.id, "demo", 60)
    assert old.token != new.token
    with pytest.raises(RunError, match="run_busy"):
        await saver.aput(saver.config, empty_checkpoint(), {"step": 0}, {})
    assert (await repo.read(owner, run.id)).checkpoint_id is None
    await repo.release(new)


async def test_cleanup_skips_an_expired_row_locked_by_another_transaction(
    database: Database,
    owner: OwnerScope,
) -> None:
    service = RunService(RunRepository(database), CIPHER, 3600)
    held = await service.create(owner, PROMPT, "demo")
    free = await service.create(owner, PROMPT, "demo")
    now = datetime.now(UTC)
    async with database.sessions.begin() as session:
        await session.execute(
            update(WorkflowRun)
            .where(WorkflowRun.id.in_([held.id, free.id]))
            .values(expires_at=now - timedelta(seconds=1))
        )
    async with database.sessions.begin() as lock:
        await lock.scalar(select(WorkflowRun.id).where(WorkflowRun.id == held.id).with_for_update())
        async with database.sessions.begin() as cleanup:
            assert await delete_expired_runs(cleanup, now, 2) == 1
        assert await lock.scalar(select(WorkflowRun.id).where(WorkflowRun.id == held.id)) == held.id
    async with database.sessions.begin() as session:
        assert await delete_expired_runs(session, now, 2) == 1


async def test_resume_rate_rejection_does_not_consume_original_deadline(
    database: Database,
    postgres_settings: Settings,
    owner: OwnerScope,
) -> None:
    repo = RunRepository(database)
    service = RunService(repo, CIPHER, 3600)
    worker = llm(Settings(gemini_user_requests_per_minute=1))
    run = await service.create(owner, PROMPT, "demo")
    await worker.generate(owner.user_id, GenerationRequest(prompt="demo hello"))
    with pytest.raises(GenerationError, match="rate_limit") as failure:
        await service.resume(owner, run.id, worker, 20)
    assert failure.value.retry_after >= 20
    assert (await repo.read(owner, run.id)).deadline_at is None
    assert (await service.resume(owner, run.id, llm(postgres_settings), 20)).status == "done"


async def test_persistence_releases_connection_before_inference_and_tools(
    database: Database,
    postgres_settings: Settings,
    owner: OwnerScope,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = database.engine.pool
    assert isinstance(pool, AsyncAdaptedQueuePool)
    queue = pool
    counts: list[int] = []
    tools: list[int] = []

    class ConnectionProbe(DemoProvider):
        async def generate_tool_turn(self, request: ToolTurnRequest) -> AssistantTurn:
            counts.append(queue.checkedout())
            return await super().generate_tool_turn(request)

    async def probe_calculator(arguments: CalculateArguments) -> CalculateResult:
        tools.append(queue.checkedout())
        return await calculate(arguments)

    monkeypatch.setattr("app.services.demo_tools.calculate", probe_calculator)
    runs = RunService(RunRepository(database), CIPHER, 3600)
    run = await runs.create(owner, PROMPT, "demo")
    worker = llm(postgres_settings, ConnectionProbe())
    assert (await runs.resume(owner, run.id, worker, 20)).status == "done"
    assert counts == [0, 0, 0]
    assert tools == [0, 0]
    assert pool.checkedout() == 0
