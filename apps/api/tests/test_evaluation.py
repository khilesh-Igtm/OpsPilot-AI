from dataclasses import replace

import pytest
from pydantic import SecretStr, ValidationError

from app.adapters.checkpoint import CheckpointCipher
from app.adapters.demo import DemoProvider
from app.core.settings import Settings
from app.evaluation import ScriptedEvaluationProvider, benchmark, evaluate
from app.evaluation_cases import CASES, Case, answer
from app.repositories.runs import RunError
from app.schemas.llm import FailureCode, GenerationRequest
from tests.test_llm import POLICY

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.parametrize("case", CASES, ids=[case.name for case in CASES])
async def test_scripted_evaluation(case: Case) -> None:
    provider = (
        DemoProvider()
        if case.failure is FailureCode.DEMO_UNSUPPORTED
        else ScriptedEvaluationProvider(case)
    )
    outcome = await evaluate(case, provider, POLICY)
    assert outcome.passed
    assert outcome.tool_calls == len(case.calls)
    assert outcome.termination == ("failed" if case.failure else "done")
    assert outcome.unknown_input_attempts + int(outcome.known_input_tokens is not None) > 0


async def test_correct_looking_text_without_tool_evidence_fails() -> None:
    case = next(case for case in CASES if case.name == "dependency")
    provider = ScriptedEvaluationProvider(replace(case, turns=(answer("126"),)))
    outcome = await evaluate(case, provider, POLICY)
    assert not outcome.passed
    assert outcome.failure == "evidence_mismatch"
    assert outcome.tool_calls == 0


async def test_benchmark_exercises_both_rejection_paths_and_releases_capacity() -> None:
    result = await benchmark()
    assert result.accepted == 13
    assert result.rejected == {"busy": 12, "rate_limit": 1}
    assert result.active_after == 0 and result.peak_active == 4
    assert result.recovery_probe_succeeded
    assert result.p50_ms <= result.p95_ms <= result.p99_ms


async def test_checkpoint_wrong_key_and_nonce_sample() -> None:
    request = GenerationRequest(prompt="synthetic")
    key = bytes(range(32))
    samples = [CheckpointCipher(key).seal(request, b"thread") for _ in range(64)]
    assert all(len(ciphertext[:12]) == 12 for ciphertext in samples)
    assert len({ciphertext[:12] for ciphertext in samples}) == len(samples)
    with pytest.raises(RunError, match="^run_checkpoint_unavailable$"):
        CheckpointCipher(bytes(32)).open(samples[0], b"thread")


@pytest.mark.parametrize("key", ["invalid", "z" * 64, "0" * 63, "0" * 65])
async def test_checkpoint_key_validation(key: str) -> None:
    with pytest.raises(ValidationError) as error:
        Settings(checkpoint_key=SecretStr(key))
    assert key not in str(error.value)
    assert Settings(checkpoint_key=None).checkpoint_key is None
