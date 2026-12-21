from asyncio import get_running_loop
from contextlib import suppress
from datetime import datetime
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from app.adapters.checkpoint import CheckpointCipher, PostgresCheckpoint, decode_checkpoint
from app.db.ownership import OwnerScope
from app.models import WorkflowRun
from app.repositories.activity import safe_tools
from app.repositories.runs import STATE_VERSION, RunError, RunMode, RunRepository
from app.schemas.llm import GenerationRequest, ToolRunResult
from app.services.llm import LLMService
from app.services.tool_runner import ToolOperation


class RunView(BaseModel):
    id: UUID
    status: str
    mode: str
    created_at: datetime
    updated_at: datetime
    expires_at: datetime
    failure: str | None
    result: ToolRunResult | None = None


class RunService:
    def __init__(self, repository: RunRepository, cipher: CheckpointCipher, retention: int) -> None:
        self._repository = repository
        self._cipher = cipher
        self._retention = retention

    def _view(self, run: WorkflowRun) -> RunView:
        result = None
        if run.status == "done":
            if run.state_version != STATE_VERSION:
                raise RunError("run_incompatible")
            checkpoint, _ = decode_checkpoint(self._cipher, run.payload, run.thread_id.bytes)
            result = checkpoint["channel_values"].get("final")
            if not isinstance(result, ToolRunResult):
                raise RunError("run_checkpoint_unavailable")
        return RunView(
            id=run.id,
            status=run.status,
            mode=run.mode,
            created_at=run.created_at,
            updated_at=run.updated_at,
            expires_at=run.expires_at,
            failure=run.failure,
            result=result,
        )

    async def create(self, scope: OwnerScope, prompt: GenerationRequest, mode: RunMode) -> RunView:
        run_id, thread_id = uuid4(), uuid4()
        run = await self._repository.create(
            scope,
            run_id=run_id,
            thread_id=thread_id,
            mode=mode,
            payload=self._cipher.seal(prompt, thread_id.bytes),
            retention=self._retention,
        )
        return self._view(run)

    async def read(self, scope: OwnerScope, run_id: UUID) -> RunView:
        return self._view(await self._repository.read(scope, run_id))

    async def activity_tools(self, scope: OwnerScope, run_id: UUID) -> list[dict[str, str]]:
        run = await self._repository.read(scope, run_id)
        if run.checkpoint_id is None or run.state_version != STATE_VERSION:
            return []
        checkpoint, _ = decode_checkpoint(self._cipher, run.payload, run.thread_id.bytes)
        operations = checkpoint["channel_values"].get("operations")
        if isinstance(operations, tuple):
            return safe_tools([op for op in operations if isinstance(op, ToolOperation)])
        return []

    async def resume(
        self,
        scope: OwnerScope,
        run_id: UUID,
        llm: LLMService,
        timeout_seconds: float,
    ) -> RunView:
        async with llm.admission(scope.user_id) as admission_deadline:
            loop = get_running_loop()
            started = loop.time()
            claim = await self._repository.claim(
                scope, run_id, llm.mode, min(timeout_seconds, admission_deadline - started)
            )
            try:
                prompt = None
                if claim.checkpoint_id is None:
                    async with self._repository.fenced(claim, payload=True) as (run, _):
                        payload = run.payload
                    decoded = self._cipher.open(payload, claim.thread_id.bytes)
                    if not isinstance(decoded, GenerationRequest):
                        raise RunError("run_checkpoint_unavailable")
                    prompt = decoded
                await llm.run_admitted_workflow(
                    prompt,
                    min(admission_deadline, started + claim.seconds),
                    checkpoint=PostgresCheckpoint(self._repository, claim, self._cipher),
                )
            finally:
                # If cleanup cannot reach PostgreSQL, the durable lease still bounds ownership.
                with suppress(RunError, SQLAlchemyError, TimeoutError):
                    await self._repository.release(claim)
        return await self.read(scope, run_id)

    async def remove(self, scope: OwnerScope, run_id: UUID) -> None:
        await self._repository.remove(scope, run_id)
