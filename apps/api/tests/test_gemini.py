import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx2
import pytest
from pydantic import SecretStr, ValidationError

from app.adapters.gemini import GeminiAdapter, gemini_client
from app.api.authentication import Authenticated, current_user
from app.core.settings import Settings
from app.main import app, lifespan
from app.models import LoginSession, User
from app.schemas.gemini import FailureCode, GenerationError, GenerationRequest, GenerationResult
from app.services.auth import csrf_token
from app.services.gemini import GeminiService

pytestmark = pytest.mark.anyio
MODEL = "gemini-synthetic"
PATH = "/api/v1/llm/generate"
ORIGIN = "http://127.0.0.1:3000"
PAYLOAD = GenerationRequest(prompt="Synthetic input.")
SUCCESS = {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": " Done "}]}}]}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def isolate_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPSPILOT_GEMINI_API_KEY", "")
    monkeypatch.setenv("OPSPILOT_DATABASE_URL", "")
    monkeypatch.setenv("OPSPILOT_FRONTEND_URL", ORIGIN)
    monkeypatch.setenv("OPSPILOT_GOOGLE_CLIENT_ID", "")


@pytest.fixture
async def api() -> AsyncIterator[httpx2.AsyncClient]:
    async with (
        lifespan(app),
        httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url=ORIGIN) as client,
    ):
        yield client


@pytest.fixture
def mutation_headers() -> Iterator[dict[str, str]]:
    token = "x" * 43
    user = User(id=uuid4(), google_sub="synthetic", email="dummy@example.test")
    session = LoginSession(user_id=user.id, created_at=datetime.now(UTC))
    app.dependency_overrides[current_user] = lambda: Authenticated(user, session, token)
    try:
        yield {"Origin": ORIGIN, "X-CSRF-Token": csrf_token(token)}
    finally:
        del app.dependency_overrides[current_user]


def test_config_and_secret_handling(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPSPILOT_GEMINI_MODEL", MODEL)
    monkeypatch.setenv("OPSPILOT_GEMINI_API_KEY", "synthetic-secret")
    settings = Settings()
    assert settings.gemini_model == MODEL
    assert "synthetic-secret" not in repr(settings)
    with pytest.raises(ValidationError) as error:
        Settings(gemini_api_key=SecretStr("synthetic bad key"))
    assert "synthetic bad key" not in str(error.value)
    for invalid in (
        {"gemini_model": None},
        {"gemini_model": "models/unsafe"},
        {"gemini_max_output_tokens": 0},
        {"gemini_max_attempts": 5},
        {"gemini_timeout_seconds": float("inf")},
        {"gemini_retry_max_seconds": 0.1},
        {"gemini_requests_per_minute": 3},
    ):
        with pytest.raises(ValidationError):
            Settings.model_validate(invalid)


async def test_signed_out_or_forged_identity_is_denied(api: httpx2.AsyncClient) -> None:
    response = await api.post(
        PATH, json={"prompt": "Synthetic"}, headers={"X-User-Id": str(uuid4())}
    )
    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"


async def test_required_csrf_and_disabled_provider(
    api: httpx2.AsyncClient,
    mutation_headers: dict[str, str],
) -> None:
    for headers in ({}, {"Origin": ORIGIN}, mutation_headers | {"Origin": "https://other.test"}):
        assert (
            await api.post(PATH, json={"prompt": "Synthetic"}, headers=headers)
        ).status_code == 403
    response = await api.post(PATH, json={"prompt": "Synthetic"}, headers=mutation_headers)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "gemini_disabled"


async def test_api_validation_rate_limit_and_no_cache(
    api: httpx2.AsyncClient,
    mutation_headers: dict[str, str],
) -> None:
    async def run(request: GenerationRequest) -> GenerationResult:
        assert request.prompt == "Synthetic"
        return GenerationResult(text="Done", finish_reason="STOP", usage=None)

    app.state.gemini = GeminiService(run, Settings(gemini_user_requests_per_minute=1))
    for payload in (
        {"prompt": "  "},
        {"prompt": "x" * 8001},
        {"prompt": 1},
        {"prompt": "synthetic-private-prompt", "max_output_tokens": 2049},
    ):
        response = await api.post(PATH, json=payload, headers=mutation_headers)
        assert response.status_code == 422
        assert "synthetic-private-prompt" not in response.text
    response = await api.post(
        PATH,
        content=b"x" * 65537,
        headers={
            **mutation_headers,
            "Content-Type": "application/json",
        },
    )
    assert response.status_code == 413
    response = await api.post(PATH, json={"prompt": " Synthetic "}, headers=mutation_headers)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"text": "Done", "finish_reason": "STOP", "usage": None}
    denied = await api.post(PATH, json={"prompt": "Synthetic"}, headers=mutation_headers)
    assert denied.status_code == 429
    assert 0 < int(denied.headers["retry-after"]) <= 60


async def test_sdk_normalizes_text_and_reports_usage() -> None:
    def respond(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path == f"/v1/models/{MODEL}:generateContent"
        assert request.url.host == "generativelanguage.googleapis.com"
        assert "synthetic-key" not in str(request.url)
        body = json.loads(request.content)
        assert body["generationConfig"]["maxOutputTokens"] == 512
        assert not body.get("tools")
        return httpx2.Response(
            200,
            json={
                "candidates": [
                    {
                        "finishReason": "MAX_TOKENS",
                        "content": {
                            "parts": [
                                {"text": " discarded ", "thought": True},
                                {"text": " One "},
                                {"text": "color "},
                            ]
                        },
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 3,
                    "candidatesTokenCount": 4,
                    "totalTokenCount": 7,
                },
            },
        )

    settings = Settings(gemini_api_key=SecretStr("synthetic-key"), gemini_model=MODEL)
    async with gemini_client(settings, httpx2.MockTransport(respond)) as client:
        result = await GeminiAdapter(client, MODEL, 512).generate(PAYLOAD)
    assert result.text == "One color"
    assert result.finish_reason == "MAX_TOKENS"
    assert result.usage is not None
    assert (result.usage.input_tokens, result.usage.output_tokens, result.usage.total_tokens) == (
        3,
        4,
        7,
    )


@pytest.mark.parametrize(
    ("status", "body", "failure"),
    [
        (200, {"promptFeedback": {"blockReason": "SAFETY"}}, FailureCode.BLOCKED),
        (200, {"candidates": [{"finishReason": "SAFETY"}]}, FailureCode.BLOCKED),
        (200, {"candidates": []}, FailureCode.EMPTY),
        (200, {"candidates": [False]}, FailureCode.MALFORMED),
        (200, SUCCESS | {"usageMetadata": {"candidatesTokenCount": 513}}, FailureCode.MALFORMED),
        (400, {"error": {"details": [{"reason": "API_KEY_INVALID"}]}}, FailureCode.CREDENTIALS),
        (403, {}, FailureCode.CREDENTIALS),
        (404, {}, FailureCode.MODEL),
        (429, {}, FailureCode.QUOTA),
    ],
)
async def test_sdk_failures_are_sanitized(
    status: int, body: dict[str, object], failure: FailureCode
) -> None:
    calls = 0

    def respond(_: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        return httpx2.Response(status, json=body | {"private": "synthetic-provider-detail"})

    settings = Settings(gemini_api_key=SecretStr("synthetic-key"), gemini_model=MODEL)
    async with gemini_client(settings, httpx2.MockTransport(respond)) as client:
        service = GeminiService(GeminiAdapter(client, MODEL, 512).generate, settings)
        with pytest.raises(GenerationError) as error:
            await service.generate(uuid4(), PAYLOAD)
    assert calls == 1
    assert str(error.value) == failure.value


@pytest.mark.parametrize("recovers", [False, True])
async def test_single_retry_layer_with_bounded_jitter(
    recovers: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    bounds: list[float] = []

    def jitter(low: float, high: float) -> float:
        assert low == 0
        bounds.append(high)
        return 0

    def respond(_: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        if calls == 3 and recovers:
            return httpx2.Response(200, json=SUCCESS)
        return httpx2.Response(503, json={"error": {"message": "synthetic-provider-detail"}})

    monkeypatch.setattr("app.services.gemini.uniform", jitter)
    settings = Settings(gemini_api_key=SecretStr("synthetic-key"), gemini_model=MODEL)
    async with gemini_client(settings, httpx2.MockTransport(respond)) as client:
        service = GeminiService(GeminiAdapter(client, MODEL, 512).generate, settings)
        if recovers:
            assert (await service.generate(uuid4(), PAYLOAD)).usage is None
        else:
            with pytest.raises(GenerationError, match="^gemini_unavailable$"):
                await service.generate(uuid4(), PAYLOAD)
    assert calls == 3
    assert bounds == [0.25, 0.5]


async def test_read_timeout_does_not_repeat_inference() -> None:
    calls = 0

    def respond(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        raise httpx2.ReadTimeout("synthetic-provider-detail", request=request)

    settings = Settings(gemini_api_key=SecretStr("synthetic-key"), gemini_model=MODEL)
    async with gemini_client(settings, httpx2.MockTransport(respond)) as client:
        service = GeminiService(GeminiAdapter(client, MODEL, 512).generate, settings)
        with pytest.raises(GenerationError, match="^gemini_timeout$"):
            await service.generate(uuid4(), PAYLOAD)
    assert calls == 1


async def test_deadline_and_capacity_release() -> None:
    started = asyncio.Event()

    async def wait(_: GenerationRequest) -> GenerationResult:
        if started.is_set():
            return GenerationResult(text="Done", finish_reason="STOP", usage=None)
        started.set()
        await asyncio.Future[None]()
        raise AssertionError("Expected cancellation")

    service = GeminiService(wait, Settings(gemini_timeout_seconds=0.1, gemini_concurrency=1))
    account = uuid4()
    async with asyncio.TaskGroup() as group:

        async def test_timeout() -> None:
            with pytest.raises(GenerationError, match="^gemini_timeout$"):
                await service.generate(account, PAYLOAD)

        group.create_task(test_timeout())
        await started.wait()
        with pytest.raises(GenerationError, match="^generation_busy$"):
            await service.generate(uuid4(), PAYLOAD)
    assert (await service.generate(account, PAYLOAD)).text == "Done"


async def test_process_limit_slides_and_accounts_are_independent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 20.0
    monkeypatch.setattr("app.services.gemini.monotonic", lambda: now)

    async def respond(_: GenerationRequest) -> GenerationResult:
        return GenerationResult(text="Done", finish_reason=None, usage=None)

    first, second = uuid4(), uuid4()
    service = GeminiService(
        respond,
        Settings(
            gemini_user_requests_per_minute=1,
            gemini_requests_per_minute=2,
        ),
    )
    await service.generate(first, PAYLOAD)
    with pytest.raises(GenerationError, match="^generation_rate_limit$"):
        await service.generate(first, PAYLOAD)
    await service.generate(second, PAYLOAD)
    with pytest.raises(GenerationError, match="^generation_rate_limit$"):
        await service.generate(uuid4(), PAYLOAD)
    now += 60
    await service.generate(first, PAYLOAD)
