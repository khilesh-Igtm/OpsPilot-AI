from collections.abc import Sequence
from os import urandom
from typing import cast

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
)
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.types import Interrupt

from app.repositories.runs import BOUNDARY_LEASE, MAX_RUN_BYTES, RunClaim, RunError, RunRepository
from app.schemas.llm import (
    AssistantTurn,
    FailureCode,
    FinishReason,
    GenerationRequest,
    TokenUsage,
    ToolCall,
    ToolExchange,
    ToolResult,
    ToolRunResult,
)
from app.services.tool_runner import KnownUsage, ToolOperation

SERDE = JsonPlusSerializer(
    pickle_fallback=False,
    allowed_json_modules=None,
    allowed_msgpack_modules=(
        AssistantTurn,
        FailureCode,
        FinishReason,
        GenerationRequest,
        Interrupt,
        KnownUsage,
        TokenUsage,
        ToolCall,
        ToolExchange,
        ToolOperation,
        ToolResult,
        ToolRunResult,
    ),
)


class CheckpointCipher:
    def __init__(self, key: bytes) -> None:
        self._cipher = AESGCM(key)

    def seal(self, value: object, context: bytes) -> bytes:
        kind, data = SERDE.dumps_typed(value)
        if kind != "msgpack" or len(data) + 28 > MAX_RUN_BYTES:
            raise RunError("run_checkpoint_unavailable")
        nonce = urandom(12)
        return nonce + self._cipher.encrypt(nonce, data, context)

    def open(self, payload: bytes, context: bytes) -> object:
        if not 28 <= len(payload) <= MAX_RUN_BYTES:
            raise RunError("run_checkpoint_unavailable")
        try:
            data = self._cipher.decrypt(payload[:12], payload[12:], context)
            return SERDE.loads_typed(("msgpack", data))
        except (InvalidTag, ValueError, TypeError):
            raise RunError("run_checkpoint_unavailable") from None


class PostgresCheckpoint(BaseCheckpointSaver[int]):
    """Retain only committed graph boundaries. An in-flight node is never replayed."""

    def __init__(
        self, repository: RunRepository, claim: RunClaim, cipher: CheckpointCipher
    ) -> None:
        super().__init__(serde=SERDE)
        self._repository = repository
        self._claim = claim
        self._cipher = cipher

    def _config(self, checkpoint_id: str | None = None) -> RunnableConfig:
        values = {"thread_id": str(self._claim.thread_id), "checkpoint_ns": ""}
        if checkpoint_id is not None:
            values["checkpoint_id"] = checkpoint_id
        return {"configurable": values}

    @property
    def config(self) -> RunnableConfig:
        return self._config()

    def _verify_config(self, config: RunnableConfig) -> dict[str, object]:
        values = cast(dict[str, object], config.get("configurable") or {})
        if (
            values.get("thread_id") != str(self._claim.thread_id)
            or values.get("checkpoint_ns", "") != ""
        ):
            raise RunError("run_checkpoint_unavailable")
        return values

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        values = self._verify_config(config)
        async with self._repository.fenced(self._claim, payload=True) as (run, _):
            checkpoint_id, payload = run.checkpoint_id, run.payload
        if checkpoint_id is None:
            return None
        if values.get("checkpoint_id") not in {None, checkpoint_id}:
            raise RunError("run_checkpoint_unavailable")
        checkpoint, step = decode_checkpoint(self._cipher, payload, self._claim.thread_id.bytes)
        if checkpoint["id"] != checkpoint_id:
            raise RunError("run_checkpoint_unavailable")
        return CheckpointTuple(self._config(checkpoint_id), checkpoint, {"step": step})

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        self._verify_config(config)
        values = checkpoint["channel_values"]
        payload = self._cipher.seal(
            {"checkpoint": checkpoint, "step": metadata["step"]}, self._claim.thread_id.bytes
        )
        async with self._repository.fenced(self._claim) as (run, now):
            assert run.deadline_at is not None
            run.payload = payload
            run.checkpoint_id = checkpoint["id"]
            run.in_node = False
            run.lease_until = min(now + BOUNDARY_LEASE, run.deadline_at)
            run.updated_at = now
            status = values.get("status")
            if status in {"done", "failed"}:
                run.status = str(status)
                failure = values.get("failure")
                run.failure = failure.value if isinstance(failure, FailureCode) else None
        return self._config(checkpoint["id"])

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, object]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        # This graph has one node per step and no delta channels or interrupts.
        # Discard partial writes and exceptions. Only aput can commit a boundary.
        self._verify_config(config)

    async def begin_node(self) -> None:
        await self._repository.begin_node(self._claim)


def decode_checkpoint(
    cipher: CheckpointCipher,
    payload: bytes,
    context: bytes,
) -> tuple[Checkpoint, int]:
    decoded = cipher.open(payload, context)
    if (
        not isinstance(decoded, dict)
        or not isinstance(decoded.get("checkpoint"), dict)
        or not isinstance(decoded.get("step"), int)
    ):
        raise RunError("run_checkpoint_unavailable")
    return cast(Checkpoint, decoded["checkpoint"]), cast(int, decoded["step"])
