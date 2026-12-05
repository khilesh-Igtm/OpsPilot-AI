import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from json import dumps
from re import fullmatch
from typing import cast

from pydantic import BaseModel, JsonValue

from app.schemas.llm import FailureCode, GenerationError, ToolCall, ToolDefinition, ToolResult

MAX_TOOL_BYTES = 2_048


class ToolPolicy(StrEnum):
    READ_ONLY = "read_only"
    SIDE_EFFECTING = "side_effecting"


type PreparedTool = Callable[[], Awaitable[ToolResult]]


@dataclass(frozen=True, slots=True)
class RegisteredTool:
    definition: ToolDefinition
    policy: ToolPolicy
    prepare: Callable[[ToolCall], PreparedTool]


def _bounded_json(value: object) -> bool:
    try:
        # Escaped JSON is ASCII, so its length also measures the byte size.
        return len(dumps(value, allow_nan=False, separators=(",", ":"))) <= MAX_TOOL_BYTES
    except (TypeError, ValueError, RecursionError):
        return False


class ToolRegistry:
    def __init__(self, *, timeout_seconds: float = 2) -> None:
        self._tools: dict[str, RegisteredTool] = {}
        self._timeout_seconds = timeout_seconds

    def register[Args: BaseModel, Result: BaseModel](
        self,
        name: str,
        description: str,
        arguments: type[Args],
        result: type[Result],
        execute: Callable[[Args], Awaitable[Result]],
        *,
        policy: ToolPolicy,
    ) -> None:
        if not fullmatch(r"[a-z][a-z0-9_]{0,63}", name) or name in self._tools:
            raise ValueError("Invalid or duplicate tool registration")

        def prepare(call: ToolCall) -> PreparedTool:
            if not isinstance(call.arguments, dict) or not _bounded_json(call.arguments):
                raise GenerationError(FailureCode.TOOL_ARGUMENTS)
            try:
                validated = arguments.model_validate(call.arguments, strict=True, extra="forbid")
            except ValueError:
                raise GenerationError(FailureCode.TOOL_ARGUMENTS) from None

            async def run() -> ToolResult:
                try:
                    async with asyncio.timeout(self._timeout_seconds):
                        output = await execute(validated)
                    if not isinstance(output, result):
                        raise GenerationError(FailureCode.TOOL_EXECUTION)
                    payload: dict[str, object] = output.model_dump(mode="python")
                    result.model_validate(payload, strict=True)
                    if not _bounded_json(payload):
                        raise GenerationError(FailureCode.TOOL_EXECUTION)
                except TimeoutError:
                    raise GenerationError(FailureCode.TOOL_TIMEOUT) from None
                except Exception as error:
                    code = (
                        FailureCode.TOOL_ARGUMENTS
                        if isinstance(error, GenerationError)
                        and error.code is FailureCode.TOOL_ARGUMENTS
                        else FailureCode.TOOL_EXECUTION
                    )
                    raise GenerationError(code) from None
                return ToolResult(call.call_id, call.name, cast(dict[str, JsonValue], payload))

            return run

        definition = ToolDefinition(name, description, arguments.model_json_schema())
        self._tools[name] = RegisteredTool(definition, policy, prepare)

    @property
    def definitions(self) -> tuple[ToolDefinition, ...]:
        return tuple(
            tool.definition for tool in self._tools.values() if tool.policy is ToolPolicy.READ_ONLY
        )

    def prepare(self, call: ToolCall) -> PreparedTool:
        tool = self._tools.get(call.name)
        if tool is None or tool.policy is not ToolPolicy.READ_ONLY:
            raise GenerationError(FailureCode.TOOL_DENIED)
        return tool.prepare(call)
