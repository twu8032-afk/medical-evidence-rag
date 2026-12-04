"""SiliconFlow's non-streaming chat-completions adapter for controlled generation."""

from dataclasses import dataclass, field
from time import perf_counter
from typing import Any

import httpx

from app.answering.generation_orchestrator import (
    GenerationProviderError,
    GenerationProviderRequest,
    GenerationProviderResult,
    GenerationProviderTimeout,
)
from app.answering.generation_pricing import (
    GenerationPricingError,
    GenerationUsage,
    PricingSnapshot,
)
from app.core.config import Settings


@dataclass
class SiliconFlowGenerationProvider:
    """Map the provider-neutral request contract onto SiliconFlow chat completions."""

    api_base_url: str
    api_key: str = field(repr=False)
    timeout_seconds: float
    pricing_snapshot: PricingSnapshot
    transport: httpx.AsyncBaseTransport | None = None

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        pricing_snapshot: PricingSnapshot,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> "SiliconFlowGenerationProvider":
        """Build from the generation-specific settings, never embedding credentials."""

        return cls(
            api_base_url=settings.generation_api_base_url,
            api_key=settings.generation_api_key,
            timeout_seconds=settings.generation_timeout_seconds,
            pricing_snapshot=pricing_snapshot,
            transport=transport,
        )

    async def generate(self, request: GenerationProviderRequest) -> GenerationProviderResult:
        """Submit one request without retries and convert only safe, typed response fields."""

        api_key = self.api_key.strip()
        if not api_key:
            raise GenerationProviderError(
                "generation_not_configured",
                "Generation API credentials are not configured.",
            )

        payload = {
            "model": request.model,
            "messages": [
                {"role": message.role, "content": message.content}
                for message in request.messages
            ],
            "max_tokens": request.max_output_tokens,
            "enable_thinking": False,
            "stream": False,
            "response_format": {"type": "json_object"},
            "n": 1,
        }
        started_at = perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds, transport=self.transport) as client:
                response = await client.post(
                    f"{self.api_base_url.rstrip('/')}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
                response.raise_for_status()
        except httpx.TimeoutException as error:
            raise GenerationProviderTimeout() from error
        except httpx.HTTPStatusError as error:
            raise GenerationProviderError(
                "provider_rejected",
                "Generation provider rejected the request.",
            ) from error
        except httpx.RequestError as error:
            raise GenerationProviderError(
                "provider_unavailable",
                "Generation provider is unavailable.",
            ) from error

        latency_ms = int((perf_counter() - started_at) * 1000)
        try:
            response_payload = response.json()
            raw_content = _content_from_response(response_payload)
            _validate_response_model(response_payload, request.model)
            provider_request_id = _optional_nonblank_string(response_payload.get("id"), "id")
            usage = _usage_from_response(response_payload)
        except GenerationProviderError:
            raise
        except (TypeError, ValueError) as error:
            raise GenerationProviderError(
                "provider_invalid_response",
                "Generation provider returned an invalid response.",
            ) from error

        return GenerationProviderResult(
            raw_content=raw_content,
            usage=usage,
            pricing_snapshot=self.pricing_snapshot,
            provider_request_id=provider_request_id,
            latency_ms=latency_ms,
            trace_id=response.headers.get("x-siliconcloud-trace-id") or None,
        )


def _content_from_response(payload: Any) -> str:
    if not isinstance(payload, dict):
        raise GenerationProviderError(
            "provider_invalid_response",
            "Generation provider returned an invalid response.",
        )
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise GenerationProviderError(
            "provider_invalid_response",
            "Generation provider returned an invalid response.",
        )
    message = choices[0].get("message")
    if not isinstance(message, dict) or not isinstance(message.get("content"), str):
        raise GenerationProviderError(
            "provider_invalid_response",
            "Generation provider returned an invalid response.",
        )
    return message["content"]


def _validate_response_model(payload: dict[str, Any], requested_model: str) -> None:
    returned_model = payload.get("model")
    if not isinstance(returned_model, str) or not returned_model.strip() or returned_model != requested_model:
        raise GenerationProviderError(
            "provider_invalid_response",
            "Generation provider returned an unexpected model.",
        )


def _optional_nonblank_string(value: Any, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise GenerationProviderError(
            "provider_invalid_response",
            f"Generation provider returned an invalid {field_name}.",
        )
    return value


def _usage_from_response(payload: dict[str, Any]) -> GenerationUsage | None:
    usage_payload = payload.get("usage")
    if usage_payload is None:
        return None
    if not isinstance(usage_payload, dict):
        raise GenerationProviderError(
            "provider_invalid_usage",
            "Generation provider returned invalid usage metadata.",
        )

    prompt_details = usage_payload.get("prompt_tokens_details")
    completion_details = usage_payload.get("completion_tokens_details")
    if prompt_details is not None and not isinstance(prompt_details, dict):
        raise GenerationProviderError(
            "provider_invalid_usage",
            "Generation provider returned invalid usage metadata.",
        )
    if completion_details is not None and not isinstance(completion_details, dict):
        raise GenerationProviderError(
            "provider_invalid_usage",
            "Generation provider returned invalid usage metadata.",
        )

    try:
        return GenerationUsage(
            prompt_tokens=usage_payload.get("prompt_tokens"),
            cached_input_tokens=(prompt_details or {}).get("cached_tokens"),
            completion_tokens=usage_payload.get("completion_tokens"),
            reasoning_tokens=(completion_details or {}).get("reasoning_tokens"),
        )
    except GenerationPricingError as error:
        raise GenerationProviderError(
            "provider_invalid_usage",
            "Generation provider returned invalid usage metadata.",
        ) from error
