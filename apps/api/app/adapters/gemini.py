import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import cast
from uuid import uuid4

import httpx2
from google import genai
from google.genai import errors, types
from pydantic import JsonValue

from app.core.settings import Settings
from app.schemas.llm import (
    AssistantTurn,
    FailureCode,
    FinishReason,
    GenerationError,
    GenerationRequest,
    GenerationResult,
    TokenUsage,
    ToolCall,
    ToolLLMProvider,
    ToolTurnRequest,
)

BLOCKED_FINISH_REASONS = {
    types.FinishReason.SAFETY,
    types.FinishReason.RECITATION,
    types.FinishReason.BLOCKLIST,
    types.FinishReason.PROHIBITED_CONTENT,
    types.FinishReason.SPII,
    types.FinishReason.IMAGE_SAFETY,
    types.FinishReason.IMAGE_PROHIBITED_CONTENT,
    types.FinishReason.IMAGE_RECITATION,
    types.FinishReason.ESCALATION,
    types.FinishReason.PUP_LIMITED_DISABLED,
    types.FinishReason.MODEL_ARMOR,
}


@asynccontextmanager
async def gemini_client(
    settings: Settings, transport: httpx2.AsyncBaseTransport | None = None
) -> AsyncIterator[genai.client.AsyncClient]:
    if settings.gemini_api_key is None:
        raise GenerationError(FailureCode.DISABLED)
    # SDK diagnostics can contain provider payloads. Keep them out of application logs.
    logging.getLogger("google_genai").setLevel(logging.CRITICAL + 1)
    with genai.Client(
        enterprise=False,
        api_key=settings.gemini_api_key.get_secret_value(),
        http_options=types.HttpOptions(
            api_version="v1",
            base_url="https://generativelanguage.googleapis.com",
            timeout=int(settings.gemini_timeout_seconds * 1000),
            retry_options=types.HttpRetryOptions(attempts=1),
            client_args={"trust_env": False},
            async_client_args={"trust_env": False, "transport": transport},
        ),
    ) as client:
        async with client.aio as async_client:
            yield async_client


def _api_failure(error: errors.APIError) -> GenerationError:
    if error.code in {401, 403}:
        return GenerationError(FailureCode.CREDENTIALS)
    if error.code == 400 and isinstance(error.details, dict):
        payload = error.details.get("error")
        details = payload.get("details") if isinstance(payload, dict) else None
        if isinstance(details, list) and any(
            isinstance(detail, dict) and detail.get("reason") == "API_KEY_INVALID"
            for detail in details
        ):
            return GenerationError(FailureCode.CREDENTIALS)
    if error.code == 404:
        return GenerationError(FailureCode.MODEL)
    if error.code == 429:
        return GenerationError(FailureCode.QUOTA)
    if error.code == 408:
        return GenerationError(FailureCode.TIMEOUT)
    if error.code in {500, 502, 503, 504}:
        return GenerationError(FailureCode.TRANSIENT)
    if error.code >= 500:
        return GenerationError(FailureCode.UNAVAILABLE)
    return GenerationError(FailureCode.REJECTED)


def _candidate(response: types.GenerateContentResponse) -> types.Candidate:
    if response.prompt_feedback and response.prompt_feedback.block_reason not in {
        None,
        types.BlockedReason.BLOCKED_REASON_UNSPECIFIED,
    }:
        raise GenerationError(FailureCode.BLOCKED)
    candidates = response.candidates or []
    if not candidates:
        raise GenerationError(FailureCode.EMPTY)
    if len(candidates) != 1:
        raise GenerationError(FailureCode.MALFORMED)
    candidate = candidates[0]
    reason = candidate.finish_reason
    if reason in BLOCKED_FINISH_REASONS or any(
        rating.blocked for rating in candidate.safety_ratings or []
    ):
        raise GenerationError(FailureCode.BLOCKED)
    if (reason is None and candidate.content is None) or reason not in {
        None,
        types.FinishReason.STOP,
        types.FinishReason.MAX_TOKENS,
    }:
        raise GenerationError(FailureCode.MALFORMED)
    return candidate


def _visible_text(candidate: types.Candidate) -> str:
    parts = candidate.content.parts if candidate.content else None
    text = "".join(part.text or "" for part in parts or [] if not part.thought).strip()
    if len(text) > 32_768:
        raise GenerationError(FailureCode.MALFORMED)
    text.encode("utf-8")
    return text


def _usage(response: types.GenerateContentResponse, limit: int) -> TokenUsage | None:
    metadata = response.usage_metadata
    if metadata is None:
        return None
    usage = TokenUsage(
        input_tokens=metadata.prompt_token_count,
        output_tokens=metadata.candidates_token_count,
        total_tokens=metadata.total_token_count,
        thinking_tokens=metadata.thoughts_token_count,
    )
    if usage.output_tokens is not None and usage.output_tokens > limit:
        raise GenerationError(FailureCode.MALFORMED)
    return usage


def _normalize(response: types.GenerateContentResponse, limit: int) -> GenerationResult:
    candidate = _candidate(response)
    if not (text := _visible_text(candidate)):
        raise GenerationError(FailureCode.EMPTY)
    reason = candidate.finish_reason
    return GenerationResult(
        text=text,
        finish_reason=FinishReason(reason.value) if reason else None,
        usage=_usage(response, limit),
    )


def _normalize_turn(response: types.GenerateContentResponse, limit: int) -> AssistantTurn:
    candidate = _candidate(response)
    reason = candidate.finish_reason
    text = _visible_text(candidate)
    content = candidate.content
    calls = []
    continuation = None
    if content is not None:
        for part in content.parts or []:
            if (call := part.function_call) is not None:
                if not call.name or call.partial_args is not None or call.will_continue is not None:
                    raise GenerationError(FailureCode.TOOL_CALL)
                calls.append(
                    ToolCall(
                        call.id if call.id is not None else f"local-{uuid4().hex}",
                        call.name,
                        cast(dict[str, JsonValue], call.args or {}),
                    )
                )
        if calls:
            if content.role not in {None, "model"}:
                raise GenerationError(FailureCode.TOOL_CALL)
            original = content.model_copy(update={"role": "model"})
            continuation = original.model_dump_json(exclude_none=True).encode("utf-8")
            if len(continuation) > 65_536:
                raise GenerationError(FailureCode.TOOL_CALL)
    if not text and not calls:
        raise GenerationError(FailureCode.EMPTY)
    return AssistantTurn(
        text,
        FinishReason(reason.value) if reason else None,
        _usage(response, limit),
        tuple(calls),
        continuation,
    )


def _tool_contents(request: ToolTurnRequest) -> list[types.Content]:
    contents = [types.Content(role="user", parts=[types.Part(text=request.prompt)])]
    for exchange in request.history:
        if exchange.assistant.continuation is None:
            raise GenerationError(FailureCode.TOOL_CALL)
        original = types.Content.model_validate_json(exchange.assistant.continuation)
        originals = [part.function_call for part in original.parts or [] if part.function_call]
        parts = []
        for native, call, result in zip(
            originals, exchange.assistant.calls, exchange.results, strict=True
        ):
            if (
                (result.call_id, result.name) != (call.call_id, call.name)
                or native.name != call.name
                or (native.id is not None and native.id != call.call_id)
            ):
                raise GenerationError(FailureCode.TOOL_CALL)
            parts.append(
                types.Part(
                    function_response=types.FunctionResponse(
                        id=native.id,
                        name=result.name,
                        response={"output": result.output},
                    )
                )
            )
        contents.extend([original, types.Content(role="user", parts=parts)])
    return contents


class GeminiAdapter:
    def __init__(self, client: genai.client.AsyncClient, model: str, max_tokens: int) -> None:
        self._client = client
        self._model = model
        self._max_tokens = max_tokens

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        return await self._attempt(
            request.prompt,
            self._config(self._max_tokens),
            lambda response: _normalize(response, self._max_tokens),
        )

    def _config(
        self,
        limit: int,
        tools: types.ToolListUnion | None = None,
        *,
        system_instruction: str | None = None,
    ) -> types.GenerateContentConfig:
        return types.GenerateContentConfig(
            candidate_count=1,
            max_output_tokens=limit,
            tools=tools,
            system_instruction=system_instruction,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )

    async def generate_tool_turn(self, request: ToolTurnRequest) -> AssistantTurn:
        limit = min(self._max_tokens, request.max_output_tokens)
        try:
            contents = _tool_contents(request)
            config = self._config(
                limit,
                [
                    types.Tool(
                        function_declarations=[
                            types.FunctionDeclaration(
                                name=tool.name,
                                description=tool.description,
                                parameters_json_schema=tool.arguments_schema,
                            )
                            for tool in request.tools
                        ]
                    )
                ],
                system_instruction=request.system_instruction,
            )
        except (ValueError, TypeError):
            raise GenerationError(FailureCode.TOOL_CALL) from None
        return await self._attempt(
            contents, config, lambda response: _normalize_turn(response, limit)
        )

    async def _attempt[T](
        self,
        contents: str | list[types.Content],
        config: types.GenerateContentConfig,
        normalize: Callable[[types.GenerateContentResponse], T],
    ) -> T:
        try:
            response = await self._client.models.generate_content(
                model=self._model,
                contents=contents,
                config=config,
            )
            return normalize(response)
        except errors.APIError as error:
            raise _api_failure(error) from None
        except (httpx2.ConnectError, httpx2.ConnectTimeout):
            raise GenerationError(FailureCode.TRANSIENT) from None
        except (httpx2.TimeoutException, TimeoutError):
            raise GenerationError(FailureCode.TIMEOUT) from None
        except httpx2.TransportError:
            raise GenerationError(FailureCode.AMBIGUOUS) from None
        except (AttributeError, TypeError, ValueError, KeyError, OverflowError):
            raise GenerationError(FailureCode.MALFORMED) from None
        except GenerationError:
            raise
        except Exception:
            raise GenerationError(FailureCode.UNEXPECTED) from None


@asynccontextmanager
async def gemini_provider(settings: Settings) -> AsyncIterator[ToolLLMProvider]:
    if settings.gemini_model is None:
        raise GenerationError(FailureCode.DISABLED)
    async with gemini_client(settings) as client:
        yield GeminiAdapter(client, settings.gemini_model, settings.gemini_max_output_tokens)
