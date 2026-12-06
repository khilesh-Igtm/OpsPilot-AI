from uuid import uuid4

import pytest

from app.adapters.checkpoint import CheckpointCipher
from app.core.llm import configured_llm
from app.core.settings import Settings
from app.demo_smoke import smoke
from app.repositories.runs import RunError
from app.schemas.llm import GenerationError, GenerationRequest

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_cipher_round_trip_rejects_tampering_and_another_thread() -> None:
    cipher = CheckpointCipher(bytes(range(32)))
    prompt = GenerationRequest(prompt="synthetic checkpoint prompt")
    sealed = cipher.seal(prompt, b"thread")
    assert b"synthetic checkpoint prompt" not in sealed
    assert cipher.seal(prompt, b"thread") != sealed
    assert cipher.open(sealed, b"thread") == prompt
    with pytest.raises(RunError, match="run_checkpoint_unavailable"):
        cipher.open(sealed, b"other-thread")
    with pytest.raises(RunError, match="run_checkpoint_unavailable"):
        cipher.open(sealed[:-1] + bytes([sealed[-1] ^ 1]), b"thread")
    with pytest.raises(RunError, match="run_checkpoint_unavailable"):
        cipher.seal({"value": "x" * (512 * 1024)}, b"thread")


async def test_demo_mode_never_initializes_gemini(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def forbidden_provider(_: Settings) -> None:
        pytest.fail("Gemini was initialized")

    monkeypatch.setattr("app.core.llm.gemini_provider", forbidden_provider)
    await smoke()
    assert "credential-free demo" in capsys.readouterr().out
    async with configured_llm(Settings(demo_mode=True, gemini_api_key=None)) as service:
        assert service is not None and service.mode == "demo"
        with pytest.raises(GenerationError, match="demo_unsupported"):
            await service.run_tools(uuid4(), GenerationRequest(prompt="unsupported"))
    async with configured_llm(Settings(demo_mode=False, gemini_api_key=None)) as service:
        assert service is None
