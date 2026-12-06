import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx2
import pytest
from fastapi import FastAPI
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import ChannelVersions, Checkpoint, CheckpointMetadata
from sqlalchemy import func, update

from app.adapters.checkpoint import CheckpointCipher, PostgresCheckpoint, decode_checkpoint
from app.adapters.demo import DemoProvider
from app.api.runs import router
from app.core.llm import generation_policy
from app.core.settings import Settings
from app.db.database import Database, create_database
from app.db.ownership import OwnerScope
from app.models import User, WorkflowRun
from app.repositories.runs import RunError, RunRepository, delete_expired_runs
from app.schemas.llm import (
    AssistantTurn,
    GenerationError,
    GenerationRequest,
    TokenUsage,
    ToolTurnRequest,
)
from app.services.demo_tools import CalculateArguments, CalculateResult, calculate, demo_registry
from app.services.llm import LLMService
from app.services.runs import RunService
from app.services.tool_runner import ToolRunner
from tests.integration.test_authorization import add_caller
from tests.oidc_fixture import ORIGIN, FakeGoogle

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]
PROMPT = GenerationRequest(prompt="demo workflow")
CIPHER = CheckpointCipher(bytes(range(32)))


@pytest.fixture
async def owner(database: Database) -> OwnerScope:
    async with database.sessions.begin() as session:
        user = User(google_sub="checkpoint-owner", email="checkpoint@example.test")
        session.add(user)
        await session.flush()
        return OwnerScope(user.id)


def llm(settings: Settings, provider: DemoProvider | None = None) -> LLMService:
    return LLMService(
        provider or DemoProvider(),
        generation_policy(settings),
        tool_runner=ToolRunner(demo_registry(), max_output_tokens=512),
        mode="demo",
    )


async def expire_claim(database: Database, run_id: UUID) -> None:
    async with database.sessions.begin() as session:
        await session.execute(
            update(WorkflowRun).where(WorkflowRun.id == run_id).values(lease_until=func.now())
        )


async def test_restart_recovery_keeps_history_budget_and_completed_tools(
    database: Database,
    postgres_settings: Settings,
    owner: OwnerScope,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    async def counted_calculator(args: CalculateArguments) -> CalculateResult:
        calls.append(args.operator)
        return await calculate(args)

    monkeypatch.setattr("app.services.demo_tools.calculate", counted_calculator)

    class ObserveProvider(DemoProvider):
        def __init__(self) -> None:
            self.requests: list[ToolTurnRequest] = []

        async def generate_tool_turn(self, request: ToolTurnRequest) -> AssistantTurn:
            self.requests.append(request)
            turn = await super().generate_tool_turn(request)
            return replace(
                turn,
                usage=TokenUsage(input_tokens=2, output_tokens=1),
                continuation=b"synthetic opaque token" if turn.calls else None,
            )

    repository = RunRepository(database)
    run = await RunService(repository, CIPHER, 3600).create(owner, PROMPT, "demo")
    claim = await repository.claim(owner, run.id, "demo", 60)

    class CrashBeforeNextNode(PostgresCheckpoint):
        starts = 0

        async def begin_node(self) -> None:
            self.starts += 1
            if self.starts == 3:
                raise RuntimeError("synthetic process interruption")
            await super().begin_node()

    old_worker = llm(postgres_settings, ObserveProvider())
    with pytest.raises(GenerationError, match="^unavailable$"):
        await old_worker.run_workflow(
            owner.user_id, PROMPT, checkpoint=CrashBeforeNextNode(repository, claim, CIPHER)
        )
    # The crashed worker never released its lease. Only its durable boundary is recoverable.
    run_before = await repository.read(owner, run.id)
    saved, _ = decode_checkpoint(CIPHER, run_before.payload, run_before.thread_id.bytes)
    state = saved["channel_values"]
    assert b"demo workflow" not in run_before.payload
    assert state["remaining_tokens"] == 8192 - 512
    assert state["attempts"] == state["rounds"] == 1
    assert "deadline" not in state
    assert state["operations"][0].status == "completed"
    assert state["history"][0].results[0].output == {"value": 42}
    assert state["history"][0].assistant.continuation == b"synthetic opaque token"
    assert state["usage"].input_tokens == 2
    await expire_claim(database, run.id)

    restarted = create_database(postgres_settings)
    assert restarted is not None
    try:
        provider = ObserveProvider()
        resumed = await RunService(RunRepository(restarted), CIPHER, 3600).resume(
            owner,
            run.id,
            llm(postgres_settings, provider),
            60,
        )
        assert resumed.status == "done" and resumed.result is not None
        assert resumed.result.text == "[demo] 126"
        assert [len(request.history) for request in provider.requests] == [1, 2]
        assert [entry.call_id for entry in provider.requests[1].history[1].results] == [
            "demo-multiply"
        ]
        assert resumed.result.tools_executed == ("calculate", "calculate")
        assert calls == ["add", "multiply"]
        stored = await repository.read(owner, run.id)
        completed, _ = decode_checkpoint(CIPHER, stored.payload, stored.thread_id.bytes)
        assert completed["channel_values"]["remaining_tokens"] == 8192 - 3 * 512
        assert completed["channel_values"]["attempts"] == 3
        assert completed["channel_values"]["usage"].input_tokens == 6
        with pytest.raises(RunError, match="run_terminal"):
            await repository.claim(owner, run.id, "demo", 60)
    finally:
        await restarted.engine.dispose()


async def test_concurrent_claims_and_stale_inflight_work_remains_uncertain(
    database: Database,
    owner: OwnerScope,
) -> None:
    run = await RunService(RunRepository(database), CIPHER, 3600).create(owner, PROMPT, "demo")
    first, second = RunRepository(database), RunRepository(database)
    outcomes = await asyncio.gather(
        first.claim(owner, run.id, "demo", 60),
        second.claim(owner, run.id, "demo", 60),
        return_exceptions=True,
    )
    wins = [value for value in outcomes if not isinstance(value, BaseException)]
    assert len(wins) == 1
    assert any(isinstance(value, RunError) and value.code == "run_busy" for value in outcomes)
    claim = wins[0]
    await first.begin_node(claim)
    await expire_claim(database, run.id)
    with pytest.raises(RunError, match="run_terminal"):
        await second.claim(owner, run.id, "demo", 60)
    assert (await second.read(owner, run.id)).status == "uncertain"
    with pytest.raises(RunError, match="run_busy"):
        await first.begin_node(claim)


async def test_mode_version_expiry_and_bounded_cleanup(
    database: Database,
    owner: OwnerScope,
) -> None:
    repository = RunRepository(database)
    runs = RunService(repository, CIPHER, 3600)
    first = await runs.create(owner, PROMPT, "demo")
    second = await runs.create(owner, PROMPT, "demo")
    with pytest.raises(RunError, match="run_incompatible"):
        await repository.claim(owner, first.id, "live", 60)
    async with database.sessions.begin() as session:
        await session.execute(
            update(WorkflowRun).where(WorkflowRun.id == second.id).values(state_version=999)
        )
    with pytest.raises(RunError, match="run_incompatible"):
        await repository.claim(owner, second.id, "demo", 60)
    past = datetime.now(UTC) - timedelta(seconds=1)
    async with database.sessions.begin() as session:
        await session.execute(update(WorkflowRun).values(expires_at=past))
        assert await delete_expired_runs(session, datetime.now(UTC), 1) == 1
    for run in (first, second):
        with pytest.raises(RunError, match="run_not_found"):
            await runs.read(owner, run.id)
    async with database.sessions.begin() as session:
        assert await delete_expired_runs(session, datetime.now(UTC), 1) == 1


async def test_checkpoint_write_failure_after_tool_is_terminal(
    database: Database,
    postgres_settings: Settings,
    owner: OwnerScope,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_save = PostgresCheckpoint.aput
    faults = 0

    async def fail_after_tool(
        saver: PostgresCheckpoint,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        versions: ChannelVersions,
    ) -> RunnableConfig:
        nonlocal faults
        if checkpoint["channel_values"].get("rounds") == 1:
            faults += 1
            raise OSError("synthetic private failure")
        return await real_save(saver, config, checkpoint, metadata, versions)

    monkeypatch.setattr(PostgresCheckpoint, "aput", fail_after_tool)
    repository = RunRepository(database)
    service = RunService(repository, CIPHER, 3600)
    run = await service.create(owner, PROMPT, "demo")
    with pytest.raises(GenerationError, match="^unavailable$"):
        await service.resume(owner, run.id, llm(postgres_settings), 30)
    assert (await service.read(owner, run.id)).status == "uncertain"
    assert faults == 1
    with pytest.raises(RunError, match="run_terminal"):
        await repository.claim(owner, run.id, "demo", 30)


async def test_cancelled_inference_keeps_uncertainty_and_releases_admission(
    database: Database,
    postgres_settings: Settings,
    owner: OwnerScope,
) -> None:
    started = asyncio.Event()

    class BlockingProvider(DemoProvider):
        async def generate_tool_turn(self, request: ToolTurnRequest) -> AssistantTurn:
            started.set()
            return await asyncio.Future[AssistantTurn]()

    service = RunService(RunRepository(database), CIPHER, 3600)
    worker = llm(postgres_settings, BlockingProvider())
    run = await service.create(owner, PROMPT, "demo")
    task = asyncio.create_task(service.resume(owner, run.id, worker, 30))
    await asyncio.wait_for(started.wait(), 10)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (await service.read(owner, run.id)).status == "uncertain"
    assert (await worker.generate(owner.user_id, GenerationRequest(prompt="demo hello"))).text


async def test_run_routes_scope_origin_csrf_and_hide_internal_state(
    database: Database,
    postgres_settings: Settings,
) -> None:
    api = FastAPI()
    api.include_router(router)
    api.state.database = database
    api.state.google = FakeGoogle().provider()
    api.state.settings = Settings(
        frontend_url=ORIGIN,
        auth_local_development=True,
        session_cookie_secure=False,
    )
    api.state.runs = RunService(RunRepository(database), CIPHER, 3600)
    api.state.llm = llm(postgres_settings)
    transport = httpx2.ASGITransport(app=api)
    base = "/api/v1/llm/runs"
    async with (
        httpx2.AsyncClient(transport=transport, base_url="https://api.test") as one,
        httpx2.AsyncClient(transport=transport, base_url="https://api.test") as two,
    ):
        anonymous = await one.post(base, json={"prompt": PROMPT.prompt})
        assert anonymous.status_code == 401
        alice = await add_caller(database, one, "run-alice")
        bob = await add_caller(database, two, "run-bob")
        assert (await one.post(base, json={"prompt": PROMPT.prompt})).status_code == 403
        created = await one.post(base, headers=alice.headers, json={"prompt": PROMPT.prompt})
        assert created.status_code == 201
        assert "no-store" in created.headers["cache-control"]
        assert "thread_id" not in created.json() and "prompt" not in created.json()
        path = base + "/" + created.json()["id"]
        assert (await two.get(path)).status_code == 404
        assert (await two.post(path + "/resume", headers=bob.headers)).status_code == 404
        assert (await two.delete(path, headers=bob.headers)).status_code == 404
        wrong = alice.headers | {"origin": "https://wrong.example"}
        assert (await one.post(path + "/resume", headers=wrong)).status_code == 403
        result = await one.post(path + "/resume", headers=alice.headers)
        assert result.status_code == 200, result.text
        assert result.json()["result"]["text"] == "[demo] 126"
        assert (await one.get(path)).json()["mode"] == "demo"
        assert (await one.delete(path, headers=alice.headers)).status_code == 204
        assert (await one.get(path)).status_code == 404
