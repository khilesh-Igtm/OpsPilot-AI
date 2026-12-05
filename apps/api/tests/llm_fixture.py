from collections import deque
from collections.abc import Awaitable, Callable

from app.schemas.llm import GenerationRequest, GenerationResult

type Step = (
    GenerationResult | Exception | Callable[[GenerationRequest], Awaitable[GenerationResult]]
)


class ScriptedProvider:
    def __init__(self, *steps: Step) -> None:
        self._steps = deque(steps)
        self.requests: list[GenerationRequest] = []

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        self.requests.append(request)
        if not self._steps:
            raise AssertionError("No scripted inference response remains")
        step = self._steps.popleft()
        if isinstance(step, Exception):
            raise step
        if callable(step):
            return await step(request)
        return step
