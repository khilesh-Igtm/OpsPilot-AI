import asyncio
from collections import Counter, deque
from collections.abc import Awaitable, Callable
from math import ceil
from random import uniform
from time import monotonic
from uuid import UUID

from app.core.settings import Settings
from app.schemas.gemini import FailureCode, GenerationError, GenerationRequest, GenerationResult


class GeminiService:
    def __init__(
        self,
        generate_once: Callable[[GenerationRequest], Awaitable[GenerationResult]],
        settings: Settings,
    ) -> None:
        self._generate_once = generate_once
        self._settings = settings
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

        if len(self._admissions) >= self._settings.gemini_requests_per_minute:
            raise GenerationError(
                FailureCode.RATE_LIMIT, retry_after=ceil(self._admissions[0][0] - now)
            )
        if self._by_account[account] >= self._settings.gemini_user_requests_per_minute:
            next_slot = next(expiry for expiry, owner in self._admissions if owner == account)
            raise GenerationError(FailureCode.RATE_LIMIT, retry_after=ceil(next_slot - now))
        if self._in_flight >= self._settings.gemini_concurrency:
            raise GenerationError(FailureCode.BUSY, retry_after=1)

        self._admissions.append((now + 60, account))
        self._by_account[account] += 1
        self._in_flight += 1

    async def generate(self, account: UUID, request: GenerationRequest) -> GenerationResult:
        # Admission and release have no await. One service belongs to one worker event loop.
        self._admit(account)
        try:
            async with asyncio.timeout(self._settings.gemini_timeout_seconds):
                return await self._generate_with_retries(request)
        except TimeoutError:
            raise GenerationError(FailureCode.TIMEOUT) from None
        finally:
            self._in_flight -= 1

    async def _generate_with_retries(self, request: GenerationRequest) -> GenerationResult:
        attempt = 1
        delay = self._settings.gemini_retry_base_seconds
        while True:
            try:
                return await self._generate_once(request)
            except GenerationError as error:
                if not error.retryable or attempt == self._settings.gemini_max_attempts:
                    raise
            await asyncio.sleep(uniform(0, delay))
            delay = min(delay * 2, self._settings.gemini_retry_max_seconds)
            attempt += 1
