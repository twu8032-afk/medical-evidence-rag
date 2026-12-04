"""Budget-protected local orchestration for a future controlled generation provider."""

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Protocol

from app.answering.generation_budget import (
    GenerationBudgetError,
    GenerationReservationRequest,
)
from app.answering.generation_pricing import (
    GenerationPricingError,
    GenerationUsage,
    PricingSnapshot,
    calculate_generation_cost_micro_usd,
    usd_to_micro_usd,
)
from app.answering.generator import (
    GenerationError,
    parse_and_validate_generation_response,
    render_controlled_generation_prompt,
)
from app.answering.generation_validator import GenerationValidationError
from app.db.models import GenerationExecutionStatus
from app.schemas.generation import GenerationRequest, GenerationResponse


logger = logging.getLogger(__name__)

INPUT_TOKEN_SAFETY_BUFFER = 32


class BudgetedGenerationError(RuntimeError):
    """A safe orchestration failure that excludes prompts, evidence, and model content."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


class GenerationProviderError(RuntimeError):
    """A provider failure whose charge status is explicit rather than guessed."""

    def __init__(
        self,
        code: str = "provider_failed",
        detail: str = "Generation provider failed.",
        *,
        no_charge_confirmation: str | None = None,
    ) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.no_charge_confirmation = no_charge_confirmation


class GenerationProviderTimeout(GenerationProviderError):
    """A timeout never establishes that the provider did not charge for a request."""

    def __init__(self) -> None:
        super().__init__("provider_timeout", "Generation provider timed out.")


@dataclass(frozen=True)
class GenerationChatMessage:
    """One immutable chat message for a controlled generation provider request."""

    role: Literal["system", "user", "assistant"]
    content: str

    def __post_init__(self) -> None:
        if not self.content:
            raise ValueError("generation chat message content must not be empty")


@dataclass(frozen=True)
class GenerationProviderRequest:
    """Provider-neutral non-streaming request metadata for one generation call."""

    model: str
    messages: tuple[GenerationChatMessage, ...]
    max_output_tokens: int

    def __post_init__(self) -> None:
        if not self.model.strip():
            raise ValueError("generation provider model must not be blank")
        if not self.messages:
            raise ValueError("generation provider request requires at least one message")
        if isinstance(self.max_output_tokens, bool) or not isinstance(self.max_output_tokens, int) or self.max_output_tokens <= 0:
            raise ValueError("generation max_output_tokens must be a positive integer")


@dataclass(frozen=True)
class GenerationProviderResult:
    """Minimal provider result needed for local budget settlement and parsing.

    ``usage`` remains None when the provider did not report it. ``reasoning_tokens``
    belongs within ``usage.completion_tokens`` and is not independently priced.
    """

    raw_content: str
    usage: GenerationUsage | None
    pricing_snapshot: PricingSnapshot
    provider_request_id: str | None = None
    latency_ms: int | None = None
    trace_id: str | None = None


class BudgetedGenerationProvider(Protocol):
    """Provider boundary that can later be backed by a real HTTP implementation."""

    async def generate(self, request: GenerationProviderRequest) -> GenerationProviderResult: ...


class GenerationTokenCounter(Protocol):
    """A model-compatible counter for the exact provider message sequence."""

    def count_messages(
        self,
        *,
        model: str,
        messages: tuple[GenerationChatMessage, ...],
    ) -> int: ...


@dataclass(frozen=True)
class GenerationThinkingPolicy:
    """Model-specific confirmation for the fixed Thinking-disabled production mode.

    A policy is intentionally unverified by default. It must be explicitly reviewed
    against the target model's documented billing semantics before a production
    composition can set it to ``verified``. A verified policy must confirm that
    Thinking is disabled and the billable output ceiling equals the request limit.
    """

    model: str
    status: Literal["verified", "unverified"] = "unverified"
    max_billable_output_tokens: int | None = None

    def __post_init__(self) -> None:
        if not self.model.strip():
            raise ValueError("generation thinking policy model must not be blank")
        if self.status not in {"verified", "unverified"}:
            raise ValueError("generation thinking policy status is invalid")
        if self.max_billable_output_tokens is not None and (
            isinstance(self.max_billable_output_tokens, bool)
            or not isinstance(self.max_billable_output_tokens, int)
            or self.max_billable_output_tokens <= 0
        ):
            raise ValueError("generation max_billable_output_tokens must be a positive integer or None")


class GenerationRuntimeSettings(Protocol):
    """The existing settings values required to construct a provider request."""

    generation_model: str
    generation_max_input_tokens: int
    generation_max_output_tokens: int
    generation_max_request_cost_usd: Decimal


class GenerationBudgetLifecycle(Protocol):
    """Only the budget lifecycle operations required by this local orchestrator."""

    async def reserve_generation_call(self, request: GenerationReservationRequest): ...

    async def mark_dispatched(self, request_id: str): ...

    async def settle_generation_call(
        self,
        request_id: str,
        usage: GenerationUsage,
        pricing_snapshot: PricingSnapshot,
        *,
        execution_status: GenerationExecutionStatus = GenerationExecutionStatus.SUCCEEDED,
        provider_request_id: str | None = None,
        latency_ms: int | None = None,
    ): ...

    async def mark_billing_unknown(
        self,
        request_id: str,
        *,
        execution_status: GenerationExecutionStatus,
        failure_code: str,
    ): ...

    async def release_confirmed_no_charge(
        self,
        request_id: str,
        *,
        provider_confirmation: str | None = None,
    ): ...

    async def mark_post_settlement_execution_status(
        self,
        request_id: str,
        *,
        execution_status: GenerationExecutionStatus,
        failure_code: str,
    ): ...


class FakeBudgetedGenerationProvider:
    """Network-free provider double with one configured result or failure."""

    def __init__(self, outcome: GenerationProviderResult | Exception) -> None:
        self._outcome = outcome
        self.call_count = 0
        self.received_requests: list[GenerationProviderRequest] = []

    async def generate(self, request: GenerationProviderRequest) -> GenerationProviderResult:
        self.call_count += 1
        self.received_requests.append(request)
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


class BudgetedGroundedGenerationOrchestrator:
    """Reserve before one provider call, settle before parsing, then validate locally."""

    def __init__(
        self,
        provider: BudgetedGenerationProvider,
        budget_service: GenerationBudgetLifecycle,
        pricing_snapshot: PricingSnapshot,
        runtime_settings: GenerationRuntimeSettings,
        *,
        token_counter: GenerationTokenCounter | None = None,
        thinking_policy: GenerationThinkingPolicy | None = None,
    ) -> None:
        self._provider = provider
        self._budget_service = budget_service
        self._pricing_snapshot = pricing_snapshot
        self._runtime_settings = runtime_settings
        self._token_counter = token_counter
        self._thinking_policy = thinking_policy

    def _count_messages(self, provider_request: GenerationProviderRequest) -> int:
        if self._pricing_snapshot.model != provider_request.model:
            raise BudgetedGenerationError(
                "generation_pricing_snapshot_mismatch",
                "Generation pricing does not match the requested model.",
            )
        if self._token_counter is None:
            raise BudgetedGenerationError(
                "generation_tokenization_unavailable",
                "Generation input tokenization is unavailable.",
            )
        try:
            local_token_count = self._token_counter.count_messages(
                model=provider_request.model,
                messages=provider_request.messages,
            )
        except Exception as error:
            raise BudgetedGenerationError(
                "generation_tokenization_unavailable",
                "Generation input tokenization is unavailable.",
            ) from error
        if isinstance(local_token_count, bool) or not isinstance(local_token_count, int) or local_token_count < 0:
            raise BudgetedGenerationError(
                "generation_tokenization_unavailable",
                "Generation input tokenization is unavailable.",
            )
        effective_input_tokens = local_token_count + INPUT_TOKEN_SAFETY_BUFFER
        if effective_input_tokens > self._runtime_settings.generation_max_input_tokens:
            raise BudgetedGenerationError(
                "generation_input_token_limit_exceeded",
                "Generation input exceeds the authorized token limit.",
            )
        return effective_input_tokens

    def _maximum_billable_output_tokens(self, provider_request: GenerationProviderRequest) -> int:
        policy = self._thinking_policy or GenerationThinkingPolicy(model=provider_request.model)
        if (
            policy.status != "verified"
            or policy.model != provider_request.model
            or policy.max_billable_output_tokens is None
            or policy.max_billable_output_tokens != provider_request.max_output_tokens
        ):
            raise BudgetedGenerationError(
                "generation_thinking_unverified",
                "Generation Thinking limits and billing are not verified for this model.",
            )
        return policy.max_billable_output_tokens

    def _calculate_reservation(self, input_tokens: int, max_billable_output_tokens: int) -> int:
        try:
            reserved_micro_usd = calculate_generation_cost_micro_usd(
                GenerationUsage(
                    prompt_tokens=input_tokens,
                    # Cached-input discounts are never assumed for a future request.
                    completion_tokens=max_billable_output_tokens,
                ),
                self._pricing_snapshot,
            )
            maximum_request_cost = usd_to_micro_usd(self._runtime_settings.generation_max_request_cost_usd)
        except (GenerationPricingError, ValueError, TypeError) as error:
            raise BudgetedGenerationError(
                "generation_reservation_unavailable",
                "Generation reservation cost cannot be calculated safely.",
            ) from error
        if reserved_micro_usd > maximum_request_cost:
            raise BudgetedGenerationError(
                "generation_request_cost_exceeded",
                "Generation maximum cost exceeds the authorized per-request limit.",
            )
        return reserved_micro_usd

    async def _mark_unknown(
        self,
        request_id: str,
        *,
        execution_status: GenerationExecutionStatus,
        failure_code: str,
    ) -> None:
        try:
            await self._budget_service.mark_billing_unknown(
                request_id,
                execution_status=execution_status,
                failure_code=failure_code,
            )
        except GenerationBudgetError as error:
            raise BudgetedGenerationError(
                "generation_billing_state_unresolved",
                "Generation billing state could not be recorded for reconciliation.",
            ) from error

    async def _mark_post_settlement_rejection(
        self,
        request_id: str,
        *,
        execution_status: GenerationExecutionStatus,
        failure_code: str,
    ) -> None:
        try:
            await self._budget_service.mark_post_settlement_execution_status(
                request_id,
                execution_status=execution_status,
                failure_code=failure_code,
            )
        except GenerationBudgetError as error:
            raise BudgetedGenerationError(
                "generation_audit_state_unresolved",
                "Generation response was rejected but its audit status could not be recorded.",
            ) from error

    async def generate(
        self,
        request: GenerationRequest,
        *,
        request_id: str,
    ) -> GenerationResponse:
        """Run exactly one budget-authorized provider attempt and local response validation."""

        prompt = render_controlled_generation_prompt(request)
        provider_request = GenerationProviderRequest(
            model=self._runtime_settings.generation_model,
            messages=(GenerationChatMessage(role="user", content=prompt),),
            max_output_tokens=self._runtime_settings.generation_max_output_tokens,
        )
        input_tokens = self._count_messages(provider_request)
        max_billable_output_tokens = self._maximum_billable_output_tokens(provider_request)
        reserved_micro_usd = self._calculate_reservation(input_tokens, max_billable_output_tokens)
        reservation = GenerationReservationRequest(
            request_id=request_id,
            prompt_version="grounded-generation-v1",
            reserved_micro_usd=reserved_micro_usd,
            input_citation_ids=tuple(item.citation_id for item in request.evidence),
            pricing_snapshot=self._pricing_snapshot,
        )
        try:
            await self._budget_service.reserve_generation_call(reservation)
            await self._budget_service.mark_dispatched(request_id)
        except GenerationBudgetError as error:
            raise BudgetedGenerationError(error.code, "Generation budget authorization failed.") from error

        try:
            result = await self._provider.generate(provider_request)
        except GenerationProviderTimeout as error:
            await self._mark_unknown(
                request_id,
                execution_status=GenerationExecutionStatus.TIMEOUT,
                failure_code=error.code,
            )
            raise BudgetedGenerationError("generation_provider_timeout", "Generation provider timed out; billing remains unknown.") from error
        except GenerationProviderError as error:
            if error.no_charge_confirmation and error.no_charge_confirmation.strip():
                try:
                    await self._budget_service.release_confirmed_no_charge(
                        request_id,
                        provider_confirmation=error.no_charge_confirmation,
                    )
                except GenerationBudgetError as release_error:
                    raise BudgetedGenerationError(
                        "generation_billing_state_unresolved",
                        "Generation charge release could not be recorded for reconciliation.",
                    ) from release_error
            else:
                await self._mark_unknown(
                    request_id,
                    execution_status=GenerationExecutionStatus.PROVIDER_FAILED,
                    failure_code=error.code,
                )
            raise BudgetedGenerationError("generation_provider_failed", "Generation provider failed; no response was returned.") from error
        except Exception as error:
            await self._mark_unknown(
                request_id,
                execution_status=GenerationExecutionStatus.PROVIDER_FAILED,
                failure_code="provider_unexpected_failure",
            )
            raise BudgetedGenerationError("generation_provider_failed", "Generation provider failed; no response was returned.") from error

        if result.pricing_snapshot != self._pricing_snapshot:
            await self._mark_unknown(
                request_id,
                execution_status=GenerationExecutionStatus.SUCCEEDED,
                failure_code="provider_pricing_snapshot_mismatch",
            )
            raise BudgetedGenerationError(
                "generation_pricing_snapshot_mismatch",
                "Generation billing remains unknown because the provider price snapshot did not match the reservation.",
            )
        if result.usage is None:
            await self._mark_unknown(
                request_id,
                execution_status=GenerationExecutionStatus.SUCCEEDED,
                failure_code="provider_usage_missing",
            )
            raise BudgetedGenerationError(
                "generation_usage_incomplete",
                "Generation provider usage is missing; the reservation remains held.",
            )

        calculated_total_tokens = (
            result.usage.prompt_tokens + result.usage.completion_tokens
            if result.usage.prompt_tokens is not None and result.usage.completion_tokens is not None
            else None
        )
        logger.info(
            "generation_provider_usage request_id=%s provider_request_id=%s trace_id=%s "
            "prompt_tokens=%s completion_tokens=%s reasoning_tokens=%s total_tokens_calculated=%s",
            request_id,
            result.provider_request_id,
            result.trace_id,
            result.usage.prompt_tokens,
            result.usage.completion_tokens,
            result.usage.reasoning_tokens,
            calculated_total_tokens,
        )

        try:
            await self._budget_service.settle_generation_call(
                request_id,
                result.usage,
                result.pricing_snapshot,
                provider_request_id=result.provider_request_id,
                latency_ms=result.latency_ms,
            )
        except GenerationBudgetError as error:
            raise BudgetedGenerationError(
                "generation_settlement_failed",
                "Generation settlement failed; no response was returned.",
            ) from error
        except Exception as error:
            raise BudgetedGenerationError(
                "generation_settlement_failed",
                "Generation settlement failed; no response was returned.",
            ) from error

        try:
            return parse_and_validate_generation_response(request, result.raw_content)
        except GenerationError as error:
            await self._mark_post_settlement_rejection(
                request_id,
                execution_status=GenerationExecutionStatus.INVALID_RESPONSE,
                failure_code=error.code,
            )
            raise
        except GenerationValidationError as error:
            await self._mark_post_settlement_rejection(
                request_id,
                execution_status=GenerationExecutionStatus.VALIDATION_REJECTED,
                failure_code=error.code,
            )
            raise
