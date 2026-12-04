import json
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from app.answering.generation_orchestrator import (
    BudgetedGenerationError,
    BudgetedGroundedGenerationOrchestrator,
    GenerationChatMessage,
    GenerationProviderError,
    GenerationProviderRequest,
    GenerationProviderTimeout,
    GenerationThinkingPolicy,
)
from app.answering.generation_pricing import SILICONFLOW_QWEN35_A3B_PRICING_V2026_12_01
from app.answering.siliconflow_generation import SiliconFlowGenerationProvider
from app.db.models import GenerationExecutionStatus
from app.schemas.generation import GenerationEvidence, GenerationRequest


PRICING = SILICONFLOW_QWEN35_A3B_PRICING_V2026_12_01
TEST_API_KEY = "test-generation-key"


class ExactTokenCounter:
    def count_messages(self, *, model, messages) -> int:
        return 10


def orchestration_settings() -> SimpleNamespace:
    return SimpleNamespace(
        generation_model="Qwen/Qwen3.5-35B-A3B",
        generation_max_input_tokens=8000,
        generation_max_output_tokens=1000,
        generation_max_request_cost_usd=Decimal("0.005"),
    )


def verified_thinking_policy() -> GenerationThinkingPolicy:
    return GenerationThinkingPolicy(
        model="Qwen/Qwen3.5-35B-A3B",
        status="verified",
        max_billable_output_tokens=1000,
    )


def provider(handler) -> SiliconFlowGenerationProvider:
    return SiliconFlowGenerationProvider(
        api_base_url="https://generation.example/v1",
        api_key=TEST_API_KEY,
        timeout_seconds=5,
        pricing_snapshot=PRICING,
        transport=httpx.MockTransport(handler),
    )


def generation_request() -> GenerationProviderRequest:
    return GenerationProviderRequest(
        model="Qwen/Qwen3.5-35B-A3B",
        messages=(
            GenerationChatMessage(role="system", content="Return JSON."),
            GenerationChatMessage(role="user", content="Synthetic prompt."),
        ),
        max_output_tokens=1000,
    )


def successful_payload(**overrides):
    payload = {
        "id": "chatcmpl-synthetic-001",
        "model": "Qwen/Qwen3.5-35B-A3B",
        "choices": [
            {
                "message": {
                    "content": '{"status":"insufficient_evidence","claims":[]}',
                    "reasoning_content": "Private model reasoning that must not leave the adapter.",
                }
            }
        ],
        "usage": {
            "prompt_tokens": 8000,
            "completion_tokens": 1000,
            "total_tokens": 9000,
            "prompt_tokens_details": {"cached_tokens": 100},
            "completion_tokens_details": {"reasoning_tokens": 250},
        },
    }
    payload.update(overrides)
    return payload


@pytest.mark.asyncio
async def test_provider_maps_non_streaming_json_mode_request_and_typed_response():
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url == "https://generation.example/v1/chat/completions"
        assert request.headers["Authorization"] == f"Bearer {TEST_API_KEY}"
        assert request.headers["Content-Type"] == "application/json"
        assert json.loads(request.content) == {
            "model": "Qwen/Qwen3.5-35B-A3B",
            "messages": [
                {"role": "system", "content": "Return JSON."},
                {"role": "user", "content": "Synthetic prompt."},
            ],
            "max_tokens": 1000,
            "enable_thinking": False,
            "stream": False,
            "response_format": {"type": "json_object"},
            "n": 1,
        }
        return httpx.Response(
            200,
            headers={"x-siliconcloud-trace-id": "trace-synthetic-001"},
            json=successful_payload(),
        )

    result = await provider(handler).generate(generation_request())

    assert result.raw_content == '{"status":"insufficient_evidence","claims":[]}'
    assert result.provider_request_id == "chatcmpl-synthetic-001"
    assert result.trace_id == "trace-synthetic-001"
    assert result.latency_ms is not None and result.latency_ms >= 0
    assert result.pricing_snapshot == PRICING
    assert result.usage is not None
    assert result.usage.prompt_tokens == 8000
    assert result.usage.cached_input_tokens == 100
    assert result.usage.completion_tokens == 1000
    assert result.usage.reasoning_tokens == 250
    assert not hasattr(result, "reasoning_content")


@pytest.mark.asyncio
async def test_missing_usage_remains_unknown_and_is_never_replaced_with_zero_tokens():
    result = await provider(
        lambda request: httpx.Response(200, json=successful_payload(usage=None))
    ).generate(generation_request())

    assert result.usage is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "usage",
    [
        {"prompt_tokens": "8000", "completion_tokens": 1000},
        {"prompt_tokens": 10, "completion_tokens": -1},
        {"prompt_tokens": 10, "completion_tokens": 5, "prompt_tokens_details": {"cached_tokens": 11}},
        {"prompt_tokens": 10, "completion_tokens": 5, "completion_tokens_details": {"reasoning_tokens": 6}},
        {"prompt_tokens": 10, "completion_tokens": 5, "prompt_tokens_details": []},
    ],
)
async def test_invalid_usage_is_rejected_without_exposing_credentials(usage):
    with pytest.raises(GenerationProviderError) as error:
        await provider(
            lambda request: httpx.Response(200, json=successful_payload(usage=usage))
        ).generate(generation_request())

    assert error.value.code == "provider_invalid_usage"
    assert TEST_API_KEY not in str(error.value)


@pytest.mark.asyncio
async def test_http_error_and_timeout_use_existing_safe_orchestrator_exception_types():
    with pytest.raises(GenerationProviderError) as rejected:
        await provider(lambda request: httpx.Response(503)).generate(generation_request())
    assert rejected.value.code == "provider_rejected"
    assert TEST_API_KEY not in str(rejected.value)

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("synthetic timeout", request=request)

    with pytest.raises(GenerationProviderTimeout) as timed_out:
        await provider(timeout_handler).generate(generation_request())
    assert timed_out.value.code == "provider_timeout"
    assert TEST_API_KEY not in str(timed_out.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, content=b"not-json"),
        httpx.Response(200, json={"id": "synthetic", "model": "Qwen/Qwen3.5-35B-A3B", "choices": []}),
        httpx.Response(200, json=successful_payload(model="other-model")),
    ],
)
async def test_invalid_response_schema_or_returned_model_is_rejected_without_raw_response_leakage(response):
    with pytest.raises(GenerationProviderError) as error:
        await provider(lambda request: response).generate(generation_request())

    assert error.value.code == "provider_invalid_response"
    assert TEST_API_KEY not in str(error.value)
    assert "Private model reasoning" not in str(error.value)


@pytest.mark.asyncio
async def test_provider_rejects_blank_credentials_without_constructing_a_request():
    unconfigured = SiliconFlowGenerationProvider(
        api_base_url="https://generation.example/v1",
        api_key="  ",
        timeout_seconds=5,
        pricing_snapshot=PRICING,
        transport=httpx.MockTransport(lambda request: pytest.fail("must not send a request")),
    )

    with pytest.raises(GenerationProviderError) as error:
        await unconfigured.generate(generation_request())

    assert error.value.code == "generation_not_configured"
    assert "credentials" in error.value.detail


class UnknownBillingBudgetRecorder:
    """Minimal in-memory lifecycle double for adapter-to-orchestrator failure mapping."""

    def __init__(self) -> None:
        self.dispatched: list[str] = []
        self.unknown: list[dict[str, object]] = []

    async def reserve_generation_call(self, request) -> None:
        return None

    async def mark_dispatched(self, request_id: str) -> None:
        self.dispatched.append(request_id)

    async def mark_billing_unknown(self, request_id: str, *, execution_status, failure_code: str) -> None:
        self.unknown.append(
            {
                "request_id": request_id,
                "execution_status": execution_status,
                "failure_code": failure_code,
            }
        )


def orchestration_request() -> GenerationRequest:
    return GenerationRequest(
        question="What does the synthetic evidence say?",
        evidence=[
            GenerationEvidence(
                citation_id="CIT-TEST-001",
                document_title="Synthetic document",
                section_path=["Synthetic section"],
                excerpt="Synthetic evidence only.",
                version="test-v1",
                effective_date=date(2026, 1, 1),
            )
        ],
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("handler", "expected_code", "expected_status", "expected_failure_code"),
    [
        (
            lambda request: httpx.Response(503),
            "generation_provider_failed",
            GenerationExecutionStatus.PROVIDER_FAILED,
            "provider_rejected",
        ),
        (
            lambda request: httpx.Response(200, json=successful_payload(usage=None)),
            "generation_usage_incomplete",
            GenerationExecutionStatus.SUCCEEDED,
            "provider_usage_missing",
        ),
    ],
)
async def test_adapter_failure_or_missing_usage_enters_existing_unknown_billing_path(
    handler,
    expected_code,
    expected_status,
    expected_failure_code,
):
    budget = UnknownBillingBudgetRecorder()
    flow = BudgetedGroundedGenerationOrchestrator(
        provider(handler),
        budget,
        PRICING,
        orchestration_settings(),
        token_counter=ExactTokenCounter(),
        thinking_policy=verified_thinking_policy(),
    )

    with pytest.raises(BudgetedGenerationError) as error:
        await flow.generate(orchestration_request(), request_id="adapter-unknown")

    assert error.value.code == expected_code
    assert budget.dispatched == ["adapter-unknown"]
    assert budget.unknown == [
        {
            "request_id": "adapter-unknown",
            "execution_status": expected_status,
            "failure_code": expected_failure_code,
        }
    ]


@pytest.mark.asyncio
async def test_adapter_timeout_enters_existing_unknown_billing_timeout_path():
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("synthetic timeout", request=request)

    budget = UnknownBillingBudgetRecorder()
    flow = BudgetedGroundedGenerationOrchestrator(
        provider(timeout_handler),
        budget,
        PRICING,
        orchestration_settings(),
        token_counter=ExactTokenCounter(),
        thinking_policy=verified_thinking_policy(),
    )

    with pytest.raises(BudgetedGenerationError) as error:
        await flow.generate(orchestration_request(), request_id="adapter-timeout")

    assert error.value.code == "generation_provider_timeout"
    assert budget.unknown == [
        {
            "request_id": "adapter-timeout",
            "execution_status": GenerationExecutionStatus.TIMEOUT,
            "failure_code": "provider_timeout",
        }
    ]
