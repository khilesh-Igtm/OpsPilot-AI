import json
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx2
import pytest
from google.genai.client import AsyncClient
from pydantic import SecretStr, ValidationError

from app.adapters.gemini import GeminiAdapter, gemini_client
from app.api.authentication import Authenticated, current_user
from app.core.llm import generation_policy
from app.core.settings import Settings
from app.main import app, lifespan
from app.models import LoginSession, User
from app.schemas.llm import (
    FailureCode,
    FinishReason,
    GenerationError,
    GenerationRequest,
    GenerationResult,
)
from app.services.auth import csrf_token
from app.services.demo_tools import demo_registry
from app.services.llm import LLMService
from app.services.tool_runner import ToolRunner
from tests.llm_fixture import ScriptedProvider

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
    monkeypatch.delenv("OPSPILOT_LLM_PROVIDER", raising=False)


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


@pytest.mark.parametrize("value", ["openai", "fallback", ""])
def test_unsupported_provider_is_a_configuration_error(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    assert Settings().llm_provider == "gemini"
    monkeypatch.setenv("OPSPILOT_LLM_PROVIDER", value)
    with pytest.raises(ValidationError, match="llm_provider"):
        Settings()


async def test_lifespan_selects_gemini_once_and_closes_after_use(
    monkeypatch: pytest.MonkeyPatch,
    mutation_headers: dict[str, str],
) -> None:
    opened = closed = requests = 0

    def reply(_: httpx2.Request) -> httpx2.Response:
        nonlocal requests
        requests += 1
        return httpx2.Response(200, json=SUCCESS)

    class ObservedTransport(httpx2.MockTransport):
        async def aclose(self) -> None:
            nonlocal closed
            closed += 1
            await super().aclose()

    @asynccontextmanager
    async def observe(settings: Settings) -> AsyncIterator[AsyncClient]:
        nonlocal opened
        opened += 1
        async with gemini_client(settings, ObservedTransport(reply)) as client:
            yield client

    monkeypatch.setattr("app.adapters.gemini.gemini_client", observe)
    monkeypatch.setenv("OPSPILOT_GEMINI_MODEL", MODEL)
    async with lifespan(app):
        assert app.state.llm is None
    assert opened == closed == 0

    monkeypatch.setenv("OPSPILOT_LLM_PROVIDER", "gemini")
    monkeypatch.setenv("OPSPILOT_GEMINI_API_KEY", "synthetic-key")
    with pytest.raises(RuntimeError, match="^synthetic shutdown$"):
        async with (
            lifespan(app),
            httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url=ORIGIN) as client,
        ):
            for _ in range(2):
                response = await client.post(
                    PATH, json={"prompt": "Synthetic"}, headers=mutation_headers
                )
                assert response.status_code == 200
                assert response.json() == {"text": "Done", "finish_reason": "STOP", "usage": None}
            assert (opened, closed, requests) == (1, 0, 2)
            raise RuntimeError("synthetic shutdown")
    assert (opened, closed, requests) == (1, 1, 2)


def test_finish_reason_keeps_phase_21_openapi_shape() -> None:
    schema = app.openapi()["components"]["schemas"]["GenerationResult"]["properties"][
        "finish_reason"
    ]
    assert schema == {"anyOf": [{"type": "string"}, {"type": "null"}], "title": "Finish Reason"}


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


@pytest.mark.parametrize(
    ("failure", "status", "public_code"),
    [
        (FailureCode.CREDENTIALS, 503, "gemini_credentials"),
        (FailureCode.MODEL, 503, "gemini_model_unavailable"),
        (FailureCode.QUOTA, 429, "gemini_quota"),
        (FailureCode.TIMEOUT, 504, "gemini_timeout"),
        (FailureCode.BLOCKED, 422, "gemini_blocked"),
        (FailureCode.EMPTY, 502, "gemini_empty"),
        (FailureCode.MALFORMED, 502, "gemini_malformed"),
        (FailureCode.REJECTED, 502, "gemini_rejected"),
        (FailureCode.UNAVAILABLE, 503, "gemini_unavailable"),
        (FailureCode.TRANSIENT, 503, "gemini_unavailable"),
        (FailureCode.AMBIGUOUS, 503, "gemini_unavailable"),
        (FailureCode.UNEXPECTED, 503, "gemini_unavailable"),
    ],
)
async def test_phase_21_public_failure_mapping(
    api: httpx2.AsyncClient,
    mutation_headers: dict[str, str],
    failure: FailureCode,
    status: int,
    public_code: str,
) -> None:
    fake = ScriptedProvider(GenerationError(failure))
    app.state.llm = LLMService(fake, generation_policy(Settings(gemini_max_attempts=1)))
    response = await api.post(PATH, json={"prompt": "Synthetic"}, headers=mutation_headers)
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert "retry-after" not in response.headers
    assert response.json()["detail"]["code"] == public_code
    assert len(fake.requests) == 1


async def test_api_validation_rate_limit_and_no_cache(
    api: httpx2.AsyncClient,
    mutation_headers: dict[str, str],
) -> None:
    async def run(request: GenerationRequest) -> GenerationResult:
        assert request.prompt == "Synthetic"
        return GenerationResult(text="Done", finish_reason=FinishReason.STOP, usage=None)

    app.state.llm = LLMService(
        ScriptedProvider(run), generation_policy(Settings(gemini_user_requests_per_minute=1))
    )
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
        service = LLMService(GeminiAdapter(client, MODEL, 512), generation_policy(settings))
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

    monkeypatch.setattr("app.services.llm.uniform", jitter)
    settings = Settings(gemini_api_key=SecretStr("synthetic-key"), gemini_model=MODEL)
    async with gemini_client(settings, httpx2.MockTransport(respond)) as client:
        service = LLMService(GeminiAdapter(client, MODEL, 512), generation_policy(settings))
        if recovers:
            assert (await service.generate(uuid4(), PAYLOAD)).usage is None
        else:
            with pytest.raises(GenerationError, match="^transient$"):
                await service.generate(uuid4(), PAYLOAD)
    assert calls == 3
    assert bounds == [0.25, 0.5]


@pytest.mark.parametrize(
    ("transport_error", "code"),
    [
        (httpx2.ReadTimeout, FailureCode.TIMEOUT),
        (httpx2.ReadError, FailureCode.AMBIGUOUS),
    ],
)
async def test_read_timeout_does_not_repeat_inference(
    transport_error: type[httpx2.TransportError],
    code: FailureCode,
) -> None:
    calls = 0

    def respond(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        raise transport_error("synthetic-provider-detail", request=request)

    settings = Settings(gemini_api_key=SecretStr("synthetic-key"), gemini_model=MODEL)
    async with gemini_client(settings, httpx2.MockTransport(respond)) as client:
        service = LLMService(GeminiAdapter(client, MODEL, 512), generation_policy(settings))
        with pytest.raises(GenerationError) as failure:
            await service.generate(uuid4(), PAYLOAD)
    assert failure.value.code is code
    assert calls == 1


@pytest.mark.parametrize("mixed", [False, True])
async def test_native_calls_keep_signatures_ids_order_and_json_results(
    api: httpx2.AsyncClient,
    mutation_headers: dict[str, str],
    mixed: bool,
) -> None:
    parts: list[dict[str, object]] = [
        {"text": "Hidden reasoning", "thought": True, "thoughtSignature": "dGhvdWdodA=="},
        {
            "functionCall": {
                "id": "provider-call",
                "name": "calculate",
                "args": {"left": 23, "right": 19, "operator": "add"},
            },
            "thoughtSignature": "c2lnbmF0dXJl",
        },
        {"functionCall": {"name": "get_current_time", "args": {}}},
    ]
    if mixed:
        parts.insert(1, {"text": "That requires a calculation. "})
    model_content = {"role": "model", "parts": parts}
    calls = 0
    request_bodies: list[dict[str, object]] = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        assert request.url.path.endswith(":generateContent")
        body = json.loads(request.content)
        request_bodies.append(body)
        assert "only the declared read-only tools" in body["systemInstruction"]["parts"][0]["text"]
        assert body["contents"][0]["role"] == "user"
        assert body["contents"][0]["parts"] == [{"text": "Synthetic"}]
        tools = body["tools"][0]["functionDeclarations"]
        assert [tool["name"] for tool in tools] == ["get_current_time", "calculate"]
        assert tools[1]["parameters_json_schema"]["additionalProperties"] is False
        assert body["generationConfig"]["maxOutputTokens"] == 512
        if calls == 1:
            assert len(body["contents"]) == 1
            return httpx2.Response(
                200,
                json={"candidates": [{"finishReason": "STOP", "content": model_content}]},
            )
        assert body["contents"][1] == model_content
        assert body["contents"][2]["role"] == "user"
        results = body["contents"][2]["parts"]
        assert results[0]["functionResponse"] == {
            "id": "provider-call",
            "name": "calculate",
            "response": {"output": {"value": 42}},
        }
        clock = results[1]["functionResponse"]
        assert "id" not in clock and clock["name"] == "get_current_time"
        assert clock["response"]["output"]["utc"].endswith("+00:00")
        return httpx2.Response(200, json=SUCCESS)

    settings = Settings(gemini_api_key=SecretStr("synthetic-key"), gemini_model=MODEL)
    async with gemini_client(settings, httpx2.MockTransport(respond)) as client:
        app.state.llm = LLMService(
            GeminiAdapter(client, MODEL, 512),
            generation_policy(settings),
            tool_runner=ToolRunner(demo_registry(), max_output_tokens=512),
        )
        response = await api.post(
            "/api/v1/llm/tools/generate",
            json={"prompt": "Synthetic"},
            headers=mutation_headers,
        )
    assert response.status_code == 200, (response.json(), request_bodies)
    assert calls == 2
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "text": "Done",
        "finish_reason": "STOP",
        "usage": None,
        "tools_executed": ["calculate", "get_current_time"],
    }


async def test_truncation_keeps_text_success_but_fails_tool_completion(
    api: httpx2.AsyncClient, mutation_headers: dict[str, str]
) -> None:
    def respond(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={
                "candidates": [
                    {"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": "Partial"}]}}
                ]
            },
        )

    settings = Settings(gemini_api_key=SecretStr("synthetic-key"), gemini_model=MODEL)
    async with gemini_client(settings, httpx2.MockTransport(respond)) as client:
        app.state.llm = LLMService(
            GeminiAdapter(client, MODEL, 512),
            generation_policy(settings),
            tool_runner=ToolRunner(demo_registry(), max_output_tokens=512),
        )
        text = await api.post(PATH, json={"prompt": "Synthetic"}, headers=mutation_headers)
        tools = await api.post(
            "/api/v1/llm/tools/generate", json={"prompt": "Synthetic"}, headers=mutation_headers
        )
    assert text.status_code == 200
    assert text.json()["finish_reason"] == "MAX_TOKENS"
    assert tools.status_code == 422
    assert tools.json()["detail"]["code"] == "tool_budget_exhausted"
    assert tools.headers["cache-control"] == "no-store"
    assert "Partial" not in tools.text


@pytest.mark.parametrize("finish", ["STOP", "SAFETY"])
async def test_native_tool_endpoint_text_only_and_blocked(finish: str) -> None:
    calls = 0

    def respond(_: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        return httpx2.Response(
            200,
            json={
                "candidates": [{"finishReason": finish, "content": {"parts": [{"text": "Done"}]}}],
            },
        )

    settings = Settings(gemini_api_key=SecretStr("synthetic-key"), gemini_model=MODEL)
    async with gemini_client(settings, httpx2.MockTransport(respond)) as client:
        service = LLMService(
            GeminiAdapter(client, MODEL, 512),
            generation_policy(settings),
            tool_runner=ToolRunner(demo_registry(), max_output_tokens=512),
        )
        if finish == "STOP":
            result = await service.run_tools(uuid4(), PAYLOAD)
            assert result.text == "Done" and not result.tools_executed
        else:
            with pytest.raises(GenerationError, match="^blocked$"):
                await service.run_tools(uuid4(), PAYLOAD)
    assert calls == 1
