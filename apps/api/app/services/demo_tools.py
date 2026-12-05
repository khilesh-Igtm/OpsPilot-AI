from collections.abc import Callable
from datetime import UTC, datetime
from math import isfinite
from operator import add, mul, sub, truediv
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.llm import FailureCode, GenerationError
from app.services.tools import ToolPolicy, ToolRegistry

MAX_NUMBER = 1_000_000_000_000
Operator = Literal["add", "subtract", "multiply", "divide"]
BoundedNumber = Annotated[float, Field(ge=-MAX_NUMBER, le=MAX_NUMBER, allow_inf_nan=False)]
OPERATIONS: dict[Operator, Callable[[float, float], float]] = {
    "add": add,
    "subtract": sub,
    "multiply": mul,
    "divide": truediv,
}


class TimeArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TimeResult(BaseModel):
    utc: str


class CalculateArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    left: BoundedNumber
    right: BoundedNumber
    operator: Operator


class CalculateResult(BaseModel):
    value: BoundedNumber


async def calculate(args: CalculateArguments) -> CalculateResult:
    try:
        value = OPERATIONS[args.operator](args.left, args.right)
    except (ZeroDivisionError, OverflowError):
        raise GenerationError(FailureCode.TOOL_ARGUMENTS) from None
    if not isfinite(value) or abs(value) > MAX_NUMBER:
        raise GenerationError(FailureCode.TOOL_ARGUMENTS)
    return CalculateResult(value=value)


def demo_registry(clock: Callable[[], datetime] | None = None) -> ToolRegistry:
    now = clock if clock is not None else lambda: datetime.now(UTC)

    async def current_time(_: TimeArguments) -> TimeResult:
        return TimeResult(utc=now().astimezone(UTC).isoformat())

    registry = ToolRegistry()
    registry.register(
        "get_current_time",
        "Get the current UTC time.",
        TimeArguments,
        TimeResult,
        current_time,
        policy=ToolPolicy.READ_ONLY,
    )
    registry.register(
        "calculate",
        "Apply one bounded arithmetic operation to two numbers.",
        CalculateArguments,
        CalculateResult,
        calculate,
        policy=ToolPolicy.READ_ONLY,
    )
    return registry
