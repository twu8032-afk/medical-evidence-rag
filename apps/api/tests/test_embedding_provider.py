import json

import httpx
import pytest

from app.indexing.embedding import EmbeddingProviderError, SiliconFlowEmbeddingProvider


@pytest.mark.asyncio
async def test_provider_returns_vectors_usage_and_request_id():
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer test-key"
        assert json.loads(request.content) == {
            "model": "test-model",
            "input": ["first", "second"],
            "encoding_format": "float",
        }
        return httpx.Response(
            200,
            headers={"x-request-id": "provider-request-1"},
            json={
                "data": [{"index": 1, "embedding": [0.3, 0.4]}, {"index": 0, "embedding": [0.1, 0.2]}],
                "usage": {"prompt_tokens": 7},
            },
        )

    provider = SiliconFlowEmbeddingProvider(
        "https://embedding.example/v1/embeddings",
        "test-key",
        "test-model",
        2,
        5,
        httpx.MockTransport(handler),
    )

    result = await provider.embed(["first", "second"])

    assert [item.vector for item in result] == [(0.1, 0.2), (0.3, 0.4)]
    assert [item.prompt_tokens for item in result] == [7, None]
    assert all(item.provider_request_id == "provider-request-1" for item in result)


@pytest.mark.asyncio
async def test_provider_rejects_missing_credentials_and_dimension_mismatch():
    unconfigured = SiliconFlowEmbeddingProvider("https://embedding.example", None, "test-model", 2, 5)
    with pytest.raises(EmbeddingProviderError, match="credentials") as missing_key:
        await unconfigured.embed(["first"])
    assert missing_key.value.code == "embedding_not_configured"

    provider = SiliconFlowEmbeddingProvider(
        "https://embedding.example",
        "test-key",
        "test-model",
        2,
        5,
        httpx.MockTransport(lambda request: httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1]}]})),
    )
    with pytest.raises(EmbeddingProviderError, match="dimension") as mismatch:
        await provider.embed(["first"])
    assert mismatch.value.code == "embedding_dimension_mismatch"


@pytest.mark.asyncio
async def test_provider_retries_transient_server_errors_within_limit():
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return httpx.Response(503)
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1, 0.2]}]})

    provider = SiliconFlowEmbeddingProvider(
        "https://embedding.example",
        "test-key",
        "test-model",
        2,
        5,
        httpx.MockTransport(handler),
        max_retries=2,
    )

    result = await provider.embed(["first"])

    assert attempts == 3
    assert result[0].vector == (0.1, 0.2)


@pytest.mark.asyncio
async def test_provider_stops_after_retry_limit():
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(503)

    provider = SiliconFlowEmbeddingProvider(
        "https://embedding.example",
        "test-key",
        "test-model",
        2,
        5,
        httpx.MockTransport(handler),
        max_retries=2,
    )

    with pytest.raises(EmbeddingProviderError) as failure:
        await provider.embed(["first"])

    assert attempts == 3
    assert failure.value.code == "embedding_provider_rejected"
