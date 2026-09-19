"""OpenAI-compatible embedding provider implementations."""

from dataclasses import dataclass
from time import perf_counter
from typing import Protocol

import httpx


class EmbeddingProviderError(RuntimeError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class EmbeddingResult:
    vector: tuple[float, ...]
    prompt_tokens: int | None
    latency_ms: int | None
    provider_request_id: str | None


class EmbeddingProvider(Protocol):
    provider_name: str
    model_name: str
    dimensions: int

    async def embed(self, inputs: list[str]) -> list[EmbeddingResult]: ...


@dataclass
class SiliconFlowEmbeddingProvider:
    api_base_url: str
    api_key: str | None
    model_name: str
    dimensions: int
    timeout_seconds: float
    transport: httpx.AsyncBaseTransport | None = None
    provider_name: str = "siliconflow"

    async def embed(self, inputs: list[str]) -> list[EmbeddingResult]:
        if not self.api_key:
            raise EmbeddingProviderError("embedding_not_configured", "Embedding API credentials are not configured.")
        if not inputs:
            return []

        started_at = perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds, transport=self.transport) as client:
                response = await client.post(
                    self.api_base_url,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json={"model": self.model_name, "input": inputs, "encoding_format": "float"},
                )
                response.raise_for_status()
        except httpx.HTTPStatusError as error:
            raise EmbeddingProviderError("embedding_provider_rejected", "Embedding provider rejected the request.") from error
        except httpx.HTTPError as error:
            raise EmbeddingProviderError("embedding_provider_unavailable", "Embedding provider is unavailable.") from error

        latency_ms = int((perf_counter() - started_at) * 1000)
        try:
            payload = response.json()
            records = sorted(payload["data"], key=lambda item: item["index"])
            vectors = [tuple(float(value) for value in record["embedding"]) for record in records]
        except (KeyError, TypeError, ValueError) as error:
            raise EmbeddingProviderError("embedding_provider_invalid_response", "Embedding provider returned an invalid response.") from error

        if len(vectors) != len(inputs) or any(len(vector) != self.dimensions for vector in vectors):
            raise EmbeddingProviderError(
                "embedding_dimension_mismatch",
                "Embedding provider returned an unexpected vector count or dimension.",
            )

        usage = payload.get("usage") or {}
        prompt_tokens = usage.get("prompt_tokens")
        if prompt_tokens is not None and not isinstance(prompt_tokens, int):
            raise EmbeddingProviderError("embedding_provider_invalid_response", "Embedding provider returned invalid usage metadata.")
        provider_request_id = response.headers.get("x-request-id") or payload.get("id")
        return [
            EmbeddingResult(
                vector,
                prompt_tokens if index == 0 else None,
                latency_ms if index == 0 else None,
                provider_request_id,
            )
            for index, vector in enumerate(vectors)
        ]
