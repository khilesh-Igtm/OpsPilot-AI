import asyncio
from collections import Counter, deque
from dataclasses import dataclass
from logging import getLogger
from math import ceil
from random import uniform
from time import monotonic
from uuid import UUID

from app.schemas.llm import (
    FailureCode,
    GenerationError,
    GenerationRequest,
    GenerationResult,
    LLMProvider,
)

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


class LLMService:
    def __init__(self, provider: LLMProvider, policy: GenerationPolicy) -> None:
        self._provider = provider
        self._policy = policy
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

        if len(self._admissions) >= self._policy.requests_per_minute:
            raise GenerationError(
                FailureCode.RATE_LIMIT, retry_after=ceil(self._admissions[0][0] - now)
            )
        if self._by_account[account] >= self._policy.user_requests_per_minute:
            next_slot = next(expiry for expiry, owner in self._admissions if owner == account)
            raise GenerationError(FailureCode.RATE_LIMIT, retry_after=ceil(next_slot - now))
        if self._in_flight >= self._policy.concurrency:
            raise GenerationError(FailureCode.BUSY, retry_after=1)

        self._admissions.append((now + 60, account))
        self._by_account[account] += 1
        self._in_flight += 1

    async def generate(self, account: UUID, request: GenerationRequest) -> GenerationResult:
        # Admission and release have no await. One service belongs to one worker event loop.
        self._admit(account)
        try:
            async with asyncio.timeout(self._policy.timeout_seconds):
                return await self._generate_with_retries(request)
        except TimeoutError:
            raise GenerationError(FailureCode.TIMEOUT) from None
        finally:
            self._in_flight -= 1

    async def _generate_with_retries(self, request: GenerationRequest) -> GenerationResult:
        attempt = 1
        delay = self._policy.retry_base_seconds
        while True:
            try:
                return await self._provider.generate(request)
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
