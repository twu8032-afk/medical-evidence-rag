import asyncio
import json
import logging
from dataclasses import FrozenInstanceError
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.answering.generation_budget import GenerationBudgetError, GenerationReservationRequest
from app.answering.generation_orchestrator import (
    BudgetedGenerationError,
    BudgetedGroundedGenerationOrchestrator,
    FakeBudgetedGenerationProvider,
    GenerationChatMessage,
    GenerationProviderError,
    GenerationProviderRequest,
    GenerationProviderResult,
    GenerationProviderTimeout,
    GenerationThinkingPolicy,
)
from app.answering.generation_pricing import (
    GenerationUsage,
    SILICONFLOW_QWEN35_A3B_PRICING_V2026_12_01,
)
from app.answering.generation_validator import GenerationValidationError
from app.answering.generator import GenerationError, render_controlled_generation_prompt
from app.db.models import GenerationExecutionStatus
from app.schemas.generation import GenerationEvidence, GenerationRequest


PRICING = SILICONFLOW_QWEN35_A3B_PRICING_V2026_12_01


class FakeBudgetService:
    """In-memory budget lifecycle recorder; it opens no database connection."""

    def __init__(self, *, reserve_error: GenerationBudgetError | None = None, settle_error: GenerationBudgetError | None = None):
        self.reserve_error = reserve_error
        self.settle_error = settle_error
        self.reservations: list[GenerationReservationRequest] = []
        self.dispatched: list[str] = []
        self.settlements: list[dict[str, object]] = []
        self.unknown: list[dict[str, object]] = []
        self.releases: list[dict[str, object]] = []
        self.post_settlement_statuses: list[dict[str, object]] = []

    async def reserve_generation_call(self, request: GenerationReservationRequest):
        if self.reserve_error:
            raise self.reserve_error
        self.reservations.append(request)

    async def mark_dispatched(self, request_id: str):
        self.dispatched.append(request_id)

    async def settle_generation_call(self, request_id, usage, pricing_snapshot, **kwargs):
        if self.settle_error:
            raise self.settle_error
        self.settlements.append(
            {"request_id": request_id, "usage": usage, "pricing_snapshot": pricing_snapshot, **kwargs}
        )

    async def mark_billing_unknown(self, request_id, *, execution_status, failure_code):
        self.unknown.append(
            {"request_id": request_id, "execution_status": execution_status, "failure_code": failure_code}
        )

    async def release_confirmed_no_charge(self, request_id, *, provider_confirmation=None):
        self.releases.append({"request_id": request_id, "provider_confirmation": provider_confirmation})

    async def mark_post_settlement_execution_status(self, request_id, *, execution_status, failure_code):
        self.post_settlement_statuses.append(
            {"request_id": request_id, "execution_status": execution_status, "failure_code": failure_code}
        )


class ExactTokenCounter:
    """Test double standing in for a target-model-compatible tokenizer."""

    def __init__(self, token_count: int | Exception) -> None:
        self._token_count = token_count
        self.received: list[tuple[str, tuple[GenerationChatMessage, ...]]] = []

    def count_messages(self, *, model: str, messages: tuple[GenerationChatMessage, ...]) -> int:
        self.received.append((model, messages))
        if isinstance(self._token_count, Exception):
            raise self._token_count
        return self._token_count


def request() -> GenerationRequest:
    return GenerationRequest(
        question="TEST_DRUG 的测试章节说明了什么？",
        evidence=[
            GenerationEvidence(
                citation_id="CIT-TEST-001",
                document_title="TEST_DRUG",
                section_path=["TEST SECTION"],
                excerpt="Synthetic evidence only; not a drug label.",
                version="test-v1",
                effective_date=date(2026, 1, 1),
            )
        ],
    )


def provider_result(response: str, *, usage: GenerationUsage | None = GenerationUsage(prompt_tokens=10, completion_tokens=5)):
    return GenerationProviderResult(
        raw_content=response,
        usage=usage,
        pricing_snapshot=PRICING,
        provider_request_id="synthetic-provider-request",
        latency_ms=12,
        trace_id="synthetic-trace",
    )


def orchestrator(provider, budget, *, token_count: int | Exception = 10, thinking_policy=None):
    return BudgetedGroundedGenerationOrchestrator(
        provider,
        budget,
        PRICING,
        SimpleNamespace(
            generation_model="Qwen/Qwen3.5-35B-A3B",
            generation_max_input_tokens=8000,
            generation_max_output_tokens=1000,
            generation_max_request_cost_usd=Decimal("0.005"),
        ),
        token_counter=ExactTokenCounter(token_count),
        thinking_policy=thinking_policy
        or GenerationThinkingPolicy(
            model="Qwen/Qwen3.5-35B-A3B",
            status="verified",
            max_billable_output_tokens=1000,
        ),
    )


def run(awaitable):
    return asyncio.run(awaitable)


def answered(text: str = "合成资料包含一项可回查事实。", citation_id: str = "CIT-TEST-001") -> str:
    return json.dumps(
        {"status": "answered", "claims": [{"text": text, "citation_ids": [citation_id]}]},
        ensure_ascii=False,
    )


def test_budgeted_generation_reserves_dispatches_settles_then_validates_one_provider_call():
    budget = FakeBudgetService()
    provider = FakeBudgetedGenerationProvider(provider_result(answered()))

    response = run(orchestrator(provider, budget).generate(request(), request_id="orchestrated-ok"))

    assert response.status == "answered"
    assert provider.call_count == 1
    assert len(budget.reservations) == 1
    assert budget.reservations[0].input_citation_ids == ("CIT-TEST-001",)
    assert budget.reservations[0].reserved_micro_usd == 1811
    assert budget.dispatched == ["orchestrated-ok"]
    assert len(budget.settlements) == 1
    assert budget.settlements[0]["usage"].completion_tokens == 5
    assert provider.received_requests == [
        GenerationProviderRequest(
            model="Qwen/Qwen3.5-35B-A3B",
            messages=(GenerationChatMessage(role="user", content=render_controlled_generation_prompt(request())),),
            max_output_tokens=1000,
        )
    ]


def test_usage_audit_log_uses_existing_request_ids_and_never_records_content(caplog):
    budget = FakeBudgetService()
    response_content = answered("Private generated answer.")
    provider = FakeBudgetedGenerationProvider(provider_result(response_content))

    with caplog.at_level(logging.INFO, logger="app.answering.generation_orchestrator"):
        run(orchestrator(provider, budget).generate(request(), request_id="audit-request-001"))

    audit_records = [record.getMessage() for record in caplog.records if record.message.startswith("generation_provider_usage")]
    assert audit_records == [
        "generation_provider_usage request_id=audit-request-001 provider_request_id=synthetic-provider-request "
        "trace_id=synthetic-trace prompt_tokens=10 completion_tokens=5 reasoning_tokens=None "
        "total_tokens_calculated=15"
    ]
    assert render_controlled_generation_prompt(request()) not in audit_records[0]
    assert "Synthetic evidence only" not in audit_records[0]
    assert response_content not in audit_records[0]


def test_generation_provider_request_is_immutable_and_rejects_invalid_required_values():
    message = GenerationChatMessage(role="user", content="PROMPT")
    provider_request = GenerationProviderRequest(
        model="Qwen/Qwen3.5-35B-A3B",
        messages=(message,),
        max_output_tokens=1000,
    )

    with pytest.raises(FrozenInstanceError):
        provider_request.max_output_tokens = 1  # type: ignore[misc]
    with pytest.raises(ValueError, match="positive integer"):
        GenerationProviderRequest(model="Qwen/Qwen3.5-35B-A3B", messages=(message,), max_output_tokens=0)
    with pytest.raises(ValueError, match="at least one message"):
        GenerationProviderRequest(model="Qwen/Qwen3.5-35B-A3B", messages=(), max_output_tokens=1000)


@pytest.mark.parametrize(
    "response,expected_exception,expected_error,expected_status",
    [
        ("not valid json", GenerationError, "generation_invalid_json", GenerationExecutionStatus.INVALID_RESPONSE),
        (
            answered(citation_id="CIT-NOT-ALLOWED"),
            GenerationValidationError,
            "generation_invalid_citation",
            GenerationExecutionStatus.VALIDATION_REJECTED,
        ),
        (
            answered("请自行停药。"),
            GenerationValidationError,
            "generation_unsafe_output",
            GenerationExecutionStatus.VALIDATION_REJECTED,
        ),
    ],
)
def test_budgeted_generation_settles_known_usage_before_parse_or_validator_rejection(
    response,
    expected_exception,
    expected_error,
    expected_status,
):
    budget = FakeBudgetService()
    provider = FakeBudgetedGenerationProvider(provider_result(response))

    with pytest.raises(expected_exception) as error:
        run(orchestrator(provider, budget).generate(request(), request_id=f"failure-{expected_error}"))

    assert getattr(error.value, "code", None) == expected_error
    assert len(budget.settlements) == 1
    assert budget.post_settlement_statuses == [
        {
            "request_id": f"failure-{expected_error}",
            "execution_status": expected_status,
            "failure_code": expected_error,
        }
    ]
    assert provider.call_count == 1
    assert response not in str(error.value)


def test_missing_usage_and_timeout_keep_the_full_reservation_unknown_without_returning_content():
    budget = FakeBudgetService()
    missing_usage = FakeBudgetedGenerationProvider(provider_result(answered(), usage=None))

    with pytest.raises(BudgetedGenerationError) as missing_error:
        run(orchestrator(missing_usage, budget).generate(request(), request_id="missing-usage"))

    assert missing_error.value.code == "generation_usage_incomplete"
    assert budget.unknown[-1]["failure_code"] == "provider_usage_missing"
    assert not budget.settlements

    timeout_budget = FakeBudgetService()
    timeout_provider = FakeBudgetedGenerationProvider(GenerationProviderTimeout())
    with pytest.raises(BudgetedGenerationError) as timeout_error:
        run(orchestrator(timeout_provider, timeout_budget).generate(request(), request_id="timeout"))

    assert timeout_error.value.code == "generation_provider_timeout"
    assert timeout_budget.unknown == [
        {"request_id": "timeout", "execution_status": GenerationExecutionStatus.TIMEOUT, "failure_code": "provider_timeout"}
    ]
    assert timeout_provider.call_count == 1


def test_provider_error_only_releases_with_explicit_no_charge_confirmation():
    unknown_budget = FakeBudgetService()
    unknown_provider = FakeBudgetedGenerationProvider(GenerationProviderError("provider_500"))
    with pytest.raises(BudgetedGenerationError):
        run(orchestrator(unknown_provider, unknown_budget).generate(request(), request_id="provider-error"))
    assert unknown_budget.unknown[-1]["failure_code"] == "provider_500"
    assert not unknown_budget.releases

    released_budget = FakeBudgetService()
    released_provider = FakeBudgetedGenerationProvider(
        GenerationProviderError("provider_rejected", no_charge_confirmation="synthetic-no-charge")
    )
    with pytest.raises(BudgetedGenerationError):
        run(orchestrator(released_provider, released_budget).generate(request(), request_id="provider-no-charge"))
    assert released_budget.releases == [
        {"request_id": "provider-no-charge", "provider_confirmation": "synthetic-no-charge"}
    ]


def test_budget_denial_or_settlement_failure_never_returns_an_answer_or_retries_provider():
    denied_budget = FakeBudgetService(reserve_error=GenerationBudgetError("generation_budget_exceeded", "synthetic"))
    denied_provider = FakeBudgetedGenerationProvider(provider_result(answered()))
    with pytest.raises(BudgetedGenerationError) as denied_error:
        run(orchestrator(denied_provider, denied_budget).generate(request(), request_id="denied"))
    assert denied_error.value.code == "generation_budget_exceeded"
    assert denied_provider.call_count == 0

    failed_budget = FakeBudgetService(settle_error=GenerationBudgetError("generation_budget_inconsistent", "synthetic"))
    failed_provider = FakeBudgetedGenerationProvider(provider_result(answered()))
    with pytest.raises(BudgetedGenerationError) as settlement_error:
        run(orchestrator(failed_provider, failed_budget).generate(request(), request_id="settlement-failure"))
    assert settlement_error.value.code == "generation_settlement_failed"
    assert failed_provider.call_count == 1


def test_same_request_id_is_stopped_by_budget_before_a_second_provider_call_and_no_prompt_or_key_is_exposed():
    budget = FakeBudgetService()
    provider = FakeBudgetedGenerationProvider(provider_result(answered()))
    flow = orchestrator(provider, budget)
    run(flow.generate(request(), request_id="idempotent"))
    budget.reserve_error = GenerationBudgetError("generation_request_already_reserved", "synthetic")

    with pytest.raises(BudgetedGenerationError) as error:
        run(flow.generate(request(), request_id="idempotent"))

    assert error.value.code == "generation_request_already_reserved"
    assert provider.call_count == 1
    assert not hasattr(flow, "generation_api_key")
    assert "Synthetic evidence" not in error.value.detail


def test_complete_final_messages_at_the_effective_input_limit_are_counted_without_evidence_truncation():
    budget = FakeBudgetService()
    provider = FakeBudgetedGenerationProvider(provider_result(answered()))
    counter = ExactTokenCounter(7968)
    flow = BudgetedGroundedGenerationOrchestrator(
        provider,
        budget,
        PRICING,
        SimpleNamespace(
            generation_model="Qwen/Qwen3.5-35B-A3B",
            generation_max_input_tokens=8000,
            generation_max_output_tokens=1000,
            generation_max_request_cost_usd=Decimal("0.005"),
        ),
        token_counter=counter,
        thinking_policy=GenerationThinkingPolicy(
            model="Qwen/Qwen3.5-35B-A3B",
            status="verified",
            max_billable_output_tokens=1000,
        ),
    )

    run(flow.generate(request(), request_id="input-limit-exact"))

    expected_prompt = render_controlled_generation_prompt(request())
    assert counter.received == [
        (
            "Qwen/Qwen3.5-35B-A3B",
            (GenerationChatMessage(role="user", content=expected_prompt),),
        )
    ]
    assert provider.received_requests[0].messages[0].content == expected_prompt
    assert "Synthetic evidence only; not a drug label." in provider.received_requests[0].messages[0].content
    assert budget.reservations[0].reserved_micro_usd == 3720


def test_input_over_limit_or_tokenizer_failure_fails_before_reservation_and_dispatch():
    too_large_budget = FakeBudgetService()
    too_large_provider = FakeBudgetedGenerationProvider(provider_result(answered()))
    with pytest.raises(BudgetedGenerationError) as too_large_error:
        run(orchestrator(too_large_provider, too_large_budget, token_count=7969).generate(request(), request_id="input-limit-over"))
    assert too_large_error.value.code == "generation_input_token_limit_exceeded"
    assert not too_large_budget.reservations
    assert not too_large_budget.dispatched
    assert too_large_provider.call_count == 0

    unavailable_budget = FakeBudgetService()
    unavailable_provider = FakeBudgetedGenerationProvider(provider_result(answered()))
    unavailable_flow = BudgetedGroundedGenerationOrchestrator(
        unavailable_provider,
        unavailable_budget,
        PRICING,
        SimpleNamespace(
            generation_model="Qwen/Qwen3.5-35B-A3B",
            generation_max_input_tokens=8000,
            generation_max_output_tokens=1000,
            generation_max_request_cost_usd=Decimal("0.005"),
        ),
        thinking_policy=GenerationThinkingPolicy(
            model="Qwen/Qwen3.5-35B-A3B",
            status="verified",
            max_billable_output_tokens=1000,
        ),
    )
    with pytest.raises(BudgetedGenerationError) as unavailable_error:
        run(unavailable_flow.generate(request(), request_id="tokenizer-missing"))
    assert unavailable_error.value.code == "generation_tokenization_unavailable"
    assert not unavailable_budget.reservations
    assert not unavailable_budget.dispatched
    assert unavailable_provider.call_count == 0

    failed_counter_budget = FakeBudgetService()
    failed_counter_provider = FakeBudgetedGenerationProvider(provider_result(answered()))
    with pytest.raises(BudgetedGenerationError) as failed_counter_error:
        run(
            orchestrator(
                failed_counter_provider,
                failed_counter_budget,
                token_count=RuntimeError("synthetic tokenizer failure"),
            ).generate(request(), request_id="tokenizer-failure")
        )
    assert failed_counter_error.value.code == "generation_tokenization_unavailable"
    assert not failed_counter_budget.reservations
    assert not failed_counter_budget.dispatched
    assert failed_counter_provider.call_count == 0


def test_unverified_or_thinking_enabled_policy_fails_before_budget_lifecycle():
    unverified_budget = FakeBudgetService()
    unverified_provider = FakeBudgetedGenerationProvider(provider_result(answered()))
    with pytest.raises(BudgetedGenerationError) as unverified_error:
        run(
            orchestrator(
                unverified_provider,
                unverified_budget,
                thinking_policy=GenerationThinkingPolicy(model="Qwen/Qwen3.5-35B-A3B"),
            ).generate(request(), request_id="thinking-unverified")
        )
    assert unverified_error.value.code == "generation_thinking_unverified"
    assert not unverified_budget.reservations
    assert not unverified_budget.dispatched
    assert unverified_provider.call_count == 0

    thinking_enabled_budget = FakeBudgetService()
    thinking_enabled_provider = FakeBudgetedGenerationProvider(provider_result(answered()))
    with pytest.raises(BudgetedGenerationError) as thinking_enabled_error:
        run(
            orchestrator(
                thinking_enabled_provider,
                thinking_enabled_budget,
                token_count=7968,
                thinking_policy=GenerationThinkingPolicy(
                    model="Qwen/Qwen3.5-35B-A3B",
                    status="verified",
                    max_billable_output_tokens=1136,
                ),
            ).generate(request(), request_id="thinking-enabled")
        )
    assert thinking_enabled_error.value.code == "generation_thinking_unverified"
    assert not thinking_enabled_budget.reservations
    assert not thinking_enabled_budget.dispatched
    assert thinking_enabled_provider.call_count == 0


def test_internal_reservation_uses_effective_input_and_fixed_output_limit():
    budget = FakeBudgetService()
    provider = FakeBudgetedGenerationProvider(provider_result(answered()))
    run(
        orchestrator(
            provider,
            budget,
            token_count=7968,
            thinking_policy=GenerationThinkingPolicy(
                model="Qwen/Qwen3.5-35B-A3B",
                status="verified",
                max_billable_output_tokens=1000,
            ),
        ).generate(request(), request_id="reservation-at-limit")
    )

    assert budget.reservations[0].reserved_micro_usd == 3720
    assert provider.call_count == 1
    with pytest.raises(TypeError):
        run(orchestrator(provider, budget).generate(request(), request_id="caller-override", reserved_micro_usd=0))
