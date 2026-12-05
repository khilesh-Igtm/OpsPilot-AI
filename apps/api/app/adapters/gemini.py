import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx2
from google import genai
from google.genai import errors, types

from app.core.settings import Settings
from app.schemas.llm import (
    FailureCode,
    FinishReason,
    GenerationError,
    GenerationRequest,
    GenerationResult,
    LLMProvider,
    TokenUsage,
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


def _normalize(response: types.GenerateContentResponse, max_tokens: int) -> GenerationResult:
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
    parts = candidate.content.parts if candidate.content else None
    text = "".join(part.text or "" for part in parts or [] if not part.thought).strip()
    if not text:
        raise GenerationError(FailureCode.EMPTY)
    if len(text) > 32_768:
        raise GenerationError(FailureCode.MALFORMED)
    text.encode("utf-8")

    metadata = response.usage_metadata
    usage = None
    if metadata is not None:
        usage = TokenUsage(
            input_tokens=metadata.prompt_token_count,
            output_tokens=metadata.candidates_token_count,
            total_tokens=metadata.total_token_count,
            thinking_tokens=metadata.thoughts_token_count,
        )
        if usage.output_tokens is not None and usage.output_tokens > max_tokens:
            raise GenerationError(FailureCode.MALFORMED)
    finish = FinishReason(reason.value) if reason else None
    return GenerationResult(text=text, finish_reason=finish, usage=usage)


class GeminiAdapter:
    def __init__(self, client: genai.client.AsyncClient, model: str, max_tokens: int) -> None:
        self._client = client
        self._model = model
        self._max_tokens = max_tokens

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        try:
            response = await self._client.models.generate_content(
                model=self._model,
                contents=request.prompt,
                config=types.GenerateContentConfig(
                    candidate_count=1,
                    max_output_tokens=self._max_tokens,
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                ),
            )
            return _normalize(response, self._max_tokens)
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
async def gemini_provider(settings: Settings) -> AsyncIterator[LLMProvider]:
    if settings.gemini_model is None:
        raise GenerationError(FailureCode.DISABLED)
    async with gemini_client(settings) as client:
        yield GeminiAdapter(client, settings.gemini_model, settings.gemini_max_output_tokens)
