"""The human checkpoint carries a binding and has no provider tools."""

from typing import TypedDict, cast

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import Checkpoint, CheckpointMetadata
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langsmith import tracing_context

from app.adapters.checkpoint import SERDE, CheckpointCipher


class ReviewState(TypedDict):
    binding: str
    accepted: bool


class Snapshot(TypedDict):
    checkpoint: Checkpoint
    metadata: CheckpointMetadata
    writes: list[tuple[str, str, object]]


def _review(state: ReviewState) -> dict[str, bool]:
    answer = interrupt(state["binding"])
    return {"accepted": answer == state["binding"]}


def _graph() -> StateGraph[ReviewState]:
    graph = StateGraph(ReviewState)
    graph.add_node("review", _review)
    graph.add_edge(START, "review")
    graph.add_edge("review", END)
    return graph


class ApprovalGraph:
    def __init__(self, cipher: CheckpointCipher) -> None:
        self._cipher = cipher
        self._builder = _graph()

    @staticmethod
    def _config(binding: str) -> RunnableConfig:
        return {
            "configurable": {"thread_id": binding, "checkpoint_ns": ""},
            "callbacks": [],
            "recursion_limit": 5,
        }

    async def suspend(self, binding: str, context: bytes) -> bytes:
        saver = InMemorySaver(serde=SERDE)
        graph = self._builder.compile(checkpointer=saver)
        config = self._config(binding)
        with tracing_context(enabled=False, parent="ignore"):
            result = await graph.ainvoke(
                {"binding": binding, "accepted": False}, config, durability="sync"
            )
        saved = await saver.aget_tuple(config)
        if not result.get("__interrupt__") or saved is None:
            raise ValueError("Approval did not suspend")
        return self._cipher.seal(
            Snapshot(
                checkpoint=saved.checkpoint,
                metadata=saved.metadata,
                writes=saved.pending_writes or [],
            ),
            context + b":review",
        )

    async def resume(self, binding: str, context: bytes, checkpoint: bytes) -> bool:
        snapshot = cast(Snapshot, self._cipher.open(checkpoint, context + b":review"))
        saver = InMemorySaver(serde=SERDE)
        config = self._config(binding)
        point = snapshot["checkpoint"]
        saved = await saver.aput(config, point, snapshot["metadata"], point["channel_versions"])
        for task, channel, value in snapshot["writes"]:
            await saver.aput_writes(saved, [(channel, value)], task)
        with tracing_context(enabled=False, parent="ignore"):
            result = await self._builder.compile(checkpointer=saver).ainvoke(
                Command(resume=binding), config, durability="sync"
            )
        return result.get("accepted") is True and not result.get("__interrupt__")
