import asyncio
from collections import Counter, deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from logging import getLogger
from math import ceil
from random import uniform
from time import monotonic
from uuid import UUID

from app.adapters.checkpoint import PostgresCheckpoint
from app.repositories.runs import RunMode
from app.schemas.llm import (
    AssistantTurn,
    FailureCode,
    GenerationError,
    GenerationRequest,
    GenerationResult,
    LLMProvider,
    ToolLLMProvider,
    ToolRunResult,
    ToolTurnRequest,
)
from app.services.tool_runner import ToolRunner, WorkflowCompletion

logger = getLogger("opspilot.llm")


@dataclass(frozen=True, slots=True, kw_only=True)
class GenerationPolicy:
    timeout_seconds: float
    max_attempts: int
    retry_base_seconds: float
    retry_max_seconds: float
    concurrency: int
    user_requests_per_minute: int
    requests_per_minute: int


class RequestAdmission:
    def __init__(
        self,
        *,
        timeout_seconds: float,
        concurrency: int,
        user_requests_per_minute: int,
        requests_per_minute: int,
    ) -> None:
        self._timeout_seconds = timeout_seconds
        self._concurrency = concurrency
        self._user_requests_per_minute = user_requests_per_minute
        self._requests_per_minute = requests_per_minute
        self._in_flight = 0
        self._admissions: deque[tuple[float, UUID]] = deque()
        self._by_account: Counter[UUID] = Counter()

    def _admit(self, account: UUID) -> None:
        now = monotonic()
        while self._admissions and self._admissions[0][0] <= now:
            _, expired = self._admissions.popleft()
            self._by_account[expired] -= 1
            if self._by_account[expired] == 0:
                del self._by_account[expired]

        if len(self._admissions) >= self._requests_per_minute:
            raise GenerationError(
                FailureCode.RATE_LIMIT, retry_after=ceil(self._admissions[0][0] - now)
            )
        if self._by_account[account] >= self._user_requests_per_minute:
            next_slot = next(expiry for expiry, owner in self._admissions if owner == account)
            raise GenerationError(FailureCode.RATE_LIMIT, retry_after=ceil(next_slot - now))
        if self._in_flight >= self._concurrency:
            raise GenerationError(FailureCode.BUSY, retry_after=1)

        self._admissions.append((now + 60, account))
        self._by_account[account] += 1
        self._in_flight += 1

    @asynccontextmanager
    async def admission(self, account: UUID) -> AsyncIterator[float]:
        # Admission and release have no await. One service belongs to one worker event loop.
        self._admit(account)
        try:
            deadline = asyncio.get_running_loop().time() + self._timeout_seconds
            async with asyncio.timeout_at(deadline):
                yield deadline
        except TimeoutError:
            raise GenerationError(FailureCode.TIMEOUT) from None
        finally:
            self._in_flight -= 1


class LLMService(RequestAdmission):
    def __init__(
        self,
        provider: LLMProvider,
        policy: GenerationPolicy,
        *,
        tool_runner: ToolRunner | None = None,
        mode: RunMode = "live",
    ) -> None:
        super().__init__(
            timeout_seconds=policy.timeout_seconds,
            concurrency=policy.concurrency,
            user_requests_per_minute=policy.user_requests_per_minute,
            requests_per_minute=policy.requests_per_minute,
        )
        self._provider = provider
        self._policy = policy
        self._tool_runner = tool_runner
        self.mode = mode

    async def generate(self, account: UUID, request: GenerationRequest) -> GenerationResult:
        async with self.admission(account):
            return await self._retry(lambda: self._provider.generate(request))

    async def run_tools(self, account: UUID, request: GenerationRequest) -> ToolRunResult:
        return (await self.run_workflow(account, request)).response

    async def run_workflow(
        self,
        account: UUID,
        request: GenerationRequest | None,
        *,
        checkpoint: PostgresCheckpoint | None = None,
    ) -> WorkflowCompletion:
        async with self.admission(account) as deadline:
            return await self.run_admitted_workflow(request, deadline, checkpoint=checkpoint)

    async def run_admitted_workflow(
        self,
        request: GenerationRequest | None,
        deadline: float,
        *,
        checkpoint: PostgresCheckpoint | None = None,
    ) -> WorkflowCompletion:
        provider = self._provider
        if self._tool_runner is None or not isinstance(provider, ToolLLMProvider):
            raise GenerationError(FailureCode.DISABLED)

        async def infer(make_request: Callable[[], ToolTurnRequest]) -> AssistantTurn:
            return await self._retry(lambda: provider.generate_tool_turn(make_request()))

        async with asyncio.timeout_at(deadline):
            return await self._tool_runner.run(
                request,
                infer,
                deadline=deadline,
                checkpointer=checkpoint,
                config=checkpoint.config if checkpoint is not None else None,
                before_node=checkpoint.begin_node if checkpoint is not None else None,
            )

    async def _retry[T](self, attempt_once: Callable[[], Awaitable[T]]) -> T:
        attempt = 1
        delay = self._policy.retry_base_seconds
        while True:
            try:
                return await attempt_once()
            except GenerationError as error:
                if not error.retryable or attempt == self._policy.max_attempts:
                    raise GenerationError(error.code) from None
            except TimeoutError:
                raise
            except Exception:
                logger.warning("llm_unexpected_provider_failure")
                raise GenerationError(FailureCode.UNEXPECTED) from None
            await asyncio.sleep(uniform(0, delay))
            delay = min(delay * 2, self._policy.retry_max_seconds)
            attempt += 1
