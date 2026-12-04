"""Transactional budget reservation and settlement for controlled generation."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.answering.generation_pricing import (
    MICRO_USD_PER_USD,
    GenerationUsage,
    PricingSnapshot,
    UsageIncompleteError,
    calculate_generation_cost_micro_usd,
)
from app.core.config import Settings
from app.db.models import (
    GenerationBillingStatus,
    GenerationBudgetPeriod,
    GenerationCall,
    GenerationExecutionStatus,
    GenerationReconciliationAction,
    GenerationReconciliationMethod,
)


# Singapore has no daylight-saving transitions, so a fixed UTC+08:00 offset
# preserves its calendar-month boundary without depending on host tzdata.
SINGAPORE_TIMEZONE = timezone(timedelta(hours=8), name="Asia/Singapore")


class GenerationBudgetError(RuntimeError):
    """A safe budget-lifecycle failure that excludes prompts, evidence, and secrets."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class GenerationReservationRequest:
    """Non-sensitive metadata needed to reserve one future generation call."""

    request_id: str
    prompt_version: str
    reserved_micro_usd: int
    input_citation_ids: tuple[str, ...]
    pricing_snapshot: PricingSnapshot

    def __post_init__(self) -> None:
        if not self.request_id.strip() or not self.prompt_version.strip():
            raise GenerationBudgetError("generation_invalid_reservation", "request_id and prompt_version are required.")
        if (
            isinstance(self.reserved_micro_usd, bool)
            or not isinstance(self.reserved_micro_usd, int)
            or self.reserved_micro_usd < 0
        ):
            raise GenerationBudgetError("generation_invalid_reservation", "reserved cost must be a non-negative integer.")
        if any(not citation_id.strip() for citation_id in self.input_citation_ids):
            raise GenerationBudgetError("generation_invalid_reservation", "citation identifiers must not be blank.")


def singapore_period_start(at: datetime) -> date:
    """Return the first calendar day of the Singapore budget month for an aware instant."""

    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("generation budget timestamps must be timezone-aware")
    local_date = at.astimezone(SINGAPORE_TIMEZONE).date()
    return local_date.replace(day=1)


def _usd_to_micro_usd(value: Decimal) -> int:
    if not isinstance(value, Decimal) or value < Decimal("0"):
        raise GenerationBudgetError("generation_invalid_budget_config", "Budget values must be non-negative Decimal amounts.")
    return int((value * MICRO_USD_PER_USD).to_integral_value(rounding=ROUND_CEILING))


def _pricing_snapshot_metadata(snapshot: PricingSnapshot) -> dict[str, str]:
    return {
        "provider": snapshot.provider,
        "model": snapshot.model,
        "currency": snapshot.currency,
        "standard_input_price_per_million": str(snapshot.standard_input_price_per_million),
        "cached_input_price_per_million": str(snapshot.cached_input_price_per_million),
        "output_price_per_million": str(snapshot.output_price_per_million),
        "pricing_version": snapshot.pricing_version,
        "verified_at": snapshot.verified_at.isoformat(),
        "source_url": snapshot.source_url,
    }


def _pricing_snapshot_from_metadata(metadata: object) -> PricingSnapshot:
    """Rebuild and validate only the immutable snapshot captured during reservation."""

    if not isinstance(metadata, dict):
        raise GenerationBudgetError("generation_pricing_snapshot_invalid", "Stored pricing snapshot is invalid.")
    try:
        return PricingSnapshot(
            provider=str(metadata["provider"]),
            model=str(metadata["model"]),
            currency=str(metadata["currency"]),
            standard_input_price_per_million=Decimal(str(metadata["standard_input_price_per_million"])),
            cached_input_price_per_million=Decimal(str(metadata["cached_input_price_per_million"])),
            output_price_per_million=Decimal(str(metadata["output_price_per_million"])),
            pricing_version=str(metadata["pricing_version"]),
            verified_at=date.fromisoformat(str(metadata["verified_at"])),
            source_url=str(metadata["source_url"]),
        )
    except (KeyError, TypeError, ValueError, InvalidOperation) as error:
        raise GenerationBudgetError("generation_pricing_snapshot_invalid", "Stored pricing snapshot is invalid.") from error


def _validate_reconciliation_audit(
    *,
    operator_id: str,
    reconciliation_method: GenerationReconciliationMethod,
    reconciliation_reference: str,
) -> tuple[str, str]:
    if not isinstance(operator_id, str) or not operator_id.strip() or len(operator_id.strip()) > 100:
        raise GenerationBudgetError("generation_invalid_reconciliation", "A non-empty reconciliation operator identifier is required.")
    if not isinstance(reconciliation_method, GenerationReconciliationMethod):
        raise GenerationBudgetError("generation_invalid_reconciliation", "A supported reconciliation method is required.")
    if (
        not isinstance(reconciliation_reference, str)
        or not reconciliation_reference.strip()
        or len(reconciliation_reference.strip()) > 200
    ):
        raise GenerationBudgetError("generation_invalid_reconciliation", "A bounded provider reconciliation reference is required.")
    return operator_id.strip(), reconciliation_reference.strip()


class GenerationBudgetService:
    """Persist short, lock-protected budget transitions without making provider calls."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession], settings: Settings) -> None:
        self._session_factory = session_factory
        self._settings = settings

    def _validate_authorized_runtime(self, pricing_snapshot: PricingSnapshot) -> None:
        if not self._settings.generation_available:
            raise GenerationBudgetError("generation_unavailable", "Generation is not enabled with an authorized runtime configuration.")
        if (
            pricing_snapshot.provider != self._settings.generation_provider
            or pricing_snapshot.model != self._settings.generation_model
        ):
            raise GenerationBudgetError(
                "generation_pricing_mismatch",
                "Pricing snapshot does not match the authorized generation provider and model.",
            )

    @staticmethod
    async def _locked_call(session: AsyncSession, request_id: str) -> GenerationCall | None:
        return await session.scalar(
            select(GenerationCall).where(GenerationCall.request_id == request_id).with_for_update()
        )

    @staticmethod
    async def _locked_period(session: AsyncSession, period_id: UUID) -> GenerationBudgetPeriod:
        period = await session.scalar(
            select(GenerationBudgetPeriod).where(GenerationBudgetPeriod.id == period_id).with_for_update()
        )
        if period is None:
            raise GenerationBudgetError("generation_budget_period_missing", "Generation budget period was not found.")
        return period

    @staticmethod
    async def _period_has_reservation_overrun(session: AsyncSession, period_id: UUID) -> bool:
        overrun_call_id = await session.scalar(
            select(GenerationCall.id)
            .where(
                GenerationCall.budget_period_id == period_id,
                GenerationCall.actual_micro_usd > GenerationCall.reserved_micro_usd,
            )
            .limit(1)
            .with_for_update()
        )
        return overrun_call_id is not None

    @staticmethod
    def _same_reservation(call: GenerationCall, request: GenerationReservationRequest) -> bool:
        return (
            call.provider == request.pricing_snapshot.provider
            and call.model == request.pricing_snapshot.model
            and call.prompt_version == request.prompt_version
            and call.reserved_micro_usd == request.reserved_micro_usd
            and tuple(call.input_citation_ids) == request.input_citation_ids
            and call.pricing_snapshot == _pricing_snapshot_metadata(request.pricing_snapshot)
        )

    async def reserve_generation_call(
        self,
        request: GenerationReservationRequest,
        *,
        now: datetime | None = None,
    ) -> GenerationCall:
        """Atomically reserve budget and create exactly one auditable generation call."""

        self._validate_authorized_runtime(request.pricing_snapshot)
        maximum_request_cost = _usd_to_micro_usd(self._settings.generation_max_request_cost_usd)
        if request.reserved_micro_usd > maximum_request_cost:
            raise GenerationBudgetError(
                "generation_request_cost_exceeded",
                "Requested reservation exceeds the authorized per-request cost limit.",
            )

        reservation_time = now or datetime.now(timezone.utc)
        period_start = singapore_period_start(reservation_time)
        budget_limit = _usd_to_micro_usd(self._settings.generation_monthly_budget_usd)
        try:
            async with self._session_factory.begin() as session:
                existing = await self._locked_call(session, request.request_id)
                if existing is not None:
                    if self._same_reservation(existing, request):
                        raise GenerationBudgetError(
                            "generation_request_already_reserved",
                            "This request_id already has a generation call and cannot be dispatched again.",
                        )
                    raise GenerationBudgetError(
                        "generation_request_id_conflict",
                        "This request_id already exists with different generation parameters.",
                    )

                period = await session.scalar(
                    select(GenerationBudgetPeriod)
                    .where(GenerationBudgetPeriod.period_start == period_start)
                    .with_for_update()
                )
                if period is None:
                    period = GenerationBudgetPeriod(
                        period_start=period_start,
                        timezone="Asia/Singapore",
                        budget_limit_micro_usd=budget_limit,
                        settled_micro_usd=0,
                        reserved_micro_usd=0,
                    )
                    session.add(period)
                    await session.flush()

                if await self._period_has_reservation_overrun(session, period.id):
                    raise GenerationBudgetError(
                        "generation_budget_overrun_locked",
                        "A prior generation call exceeded its reservation; this budget period requires reconciliation.",
                    )

                if period.settled_micro_usd + period.reserved_micro_usd + request.reserved_micro_usd > period.budget_limit_micro_usd:
                    raise GenerationBudgetError(
                        "generation_budget_exceeded",
                        "Monthly generation budget is insufficient for this reservation.",
                    )

                period.reserved_micro_usd += request.reserved_micro_usd
                call = GenerationCall(
                    request_id=request.request_id,
                    budget_period_id=period.id,
                    provider=request.pricing_snapshot.provider,
                    model=request.pricing_snapshot.model,
                    prompt_version=request.prompt_version,
                    reserved_micro_usd=request.reserved_micro_usd,
                    actual_micro_usd=None,
                    input_tokens=None,
                    cached_input_tokens=None,
                    output_tokens=None,
                    reasoning_tokens=None,
                    provider_request_id=None,
                    execution_status=GenerationExecutionStatus.RESERVED,
                    billing_status=GenerationBillingStatus.RESERVED,
                    input_citation_ids=list(request.input_citation_ids),
                    claim_citation_map={},
                    output_sha256=None,
                    failure_code=None,
                    pricing_snapshot=_pricing_snapshot_metadata(request.pricing_snapshot),
                    latency_ms=None,
                    dispatched_at=None,
                    settled_at=None,
                )
                session.add(call)
                await session.flush()
                return call
        except IntegrityError as error:
            # PostgreSQL's unique request_id/period_start constraints prevent concurrent duplicate reservations.
            raise GenerationBudgetError(
                "generation_reservation_conflict",
                "A concurrent reservation conflict occurred; retry from the stored request state before dispatching.",
            ) from error

    async def mark_dispatched(self, request_id: str, *, now: datetime | None = None) -> GenerationCall:
        """Record dispatch immediately before a future provider request, in a short transaction."""

        async with self._session_factory.begin() as session:
            call = await self._locked_call(session, request_id)
            if call is None:
                raise GenerationBudgetError("generation_call_missing", "Generation call was not found.")
            if call.execution_status != GenerationExecutionStatus.RESERVED or call.billing_status != GenerationBillingStatus.RESERVED:
                raise GenerationBudgetError("generation_invalid_transition", "Only a reserved call can be marked dispatched.")
            call.execution_status = GenerationExecutionStatus.DISPATCHED
            call.dispatched_at = now or datetime.now(timezone.utc)
            return call

    async def settle_generation_call(
        self,
        request_id: str,
        usage: GenerationUsage,
        pricing_snapshot: PricingSnapshot,
        *,
        execution_status: GenerationExecutionStatus = GenerationExecutionStatus.SUCCEEDED,
        provider_request_id: str | None = None,
        latency_ms: int | None = None,
        now: datetime | None = None,
    ) -> GenerationCall:
        """Settle one dispatched/unknown call and release only unused reserved budget."""

        self._validate_authorized_runtime(pricing_snapshot)
        if execution_status not in {
            GenerationExecutionStatus.SUCCEEDED,
            GenerationExecutionStatus.INVALID_RESPONSE,
            GenerationExecutionStatus.VALIDATION_REJECTED,
        }:
            raise GenerationBudgetError("generation_invalid_transition", "Settlement requires a completed provider execution status.")
        if latency_ms is not None and latency_ms < 0:
            raise GenerationBudgetError("generation_invalid_latency", "Generation latency must be non-negative.")
        try:
            actual_micro_usd = calculate_generation_cost_micro_usd(usage, pricing_snapshot)
        except UsageIncompleteError as error:
            await self.mark_billing_unknown(
                request_id,
                execution_status=execution_status,
                failure_code="provider_usage_incomplete",
            )
            raise GenerationBudgetError(
                "generation_usage_incomplete",
                "Provider usage is incomplete; the full reservation remains held pending reconciliation.",
            ) from error

        async with self._session_factory.begin() as session:
            call = await self._locked_call(session, request_id)
            if call is None:
                raise GenerationBudgetError("generation_call_missing", "Generation call was not found.")
            if call.billing_status in {GenerationBillingStatus.SETTLED, GenerationBillingStatus.RELEASED}:
                raise GenerationBudgetError("generation_invalid_transition", "A settled or released call cannot be settled again.")
            if call.execution_status == GenerationExecutionStatus.RESERVED:
                raise GenerationBudgetError("generation_invalid_transition", "A call must be dispatched before settlement.")
            if call.pricing_snapshot != _pricing_snapshot_metadata(pricing_snapshot):
                raise GenerationBudgetError(
                    "generation_pricing_snapshot_mismatch",
                    "Settlement must use the pricing snapshot frozen at reservation time.",
                )

            period = await self._locked_period(session, call.budget_period_id)
            if period.reserved_micro_usd < call.reserved_micro_usd:
                raise GenerationBudgetError("generation_budget_inconsistent", "Budget reservation is missing from the monthly ledger.")

            period.reserved_micro_usd -= call.reserved_micro_usd
            period.settled_micro_usd += actual_micro_usd
            call.actual_micro_usd = actual_micro_usd
            call.input_tokens = usage.prompt_tokens
            call.cached_input_tokens = usage.cached_input_tokens
            call.output_tokens = usage.completion_tokens
            call.reasoning_tokens = usage.reasoning_tokens
            call.provider_request_id = provider_request_id
            call.execution_status = execution_status
            call.billing_status = GenerationBillingStatus.SETTLED
            call.pricing_snapshot = _pricing_snapshot_metadata(pricing_snapshot)
            call.latency_ms = latency_ms
            call.settled_at = now or datetime.now(timezone.utc)
            if actual_micro_usd > call.reserved_micro_usd:
                call.failure_code = "generation_actual_cost_exceeded_reservation"
            return call

    async def mark_post_settlement_execution_status(
        self,
        request_id: str,
        *,
        execution_status: GenerationExecutionStatus,
        failure_code: str,
    ) -> GenerationCall:
        """Record a local post-provider rejection without changing settled billing data."""

        if execution_status not in {
            GenerationExecutionStatus.INVALID_RESPONSE,
            GenerationExecutionStatus.VALIDATION_REJECTED,
        }:
            raise GenerationBudgetError(
                "generation_invalid_transition",
                "Only invalid-response or validation-rejected status can follow settlement.",
            )
        if not failure_code.strip():
            raise GenerationBudgetError("generation_invalid_transition", "A post-settlement failure code is required.")

        async with self._session_factory.begin() as session:
            call = await self._locked_call(session, request_id)
            if call is None:
                raise GenerationBudgetError("generation_call_missing", "Generation call was not found.")
            if call.billing_status != GenerationBillingStatus.SETTLED:
                raise GenerationBudgetError(
                    "generation_invalid_transition",
                    "Only a settled generation call can receive a post-settlement execution status.",
                )
            if call.execution_status != GenerationExecutionStatus.SUCCEEDED:
                raise GenerationBudgetError(
                    "generation_invalid_transition",
                    "A post-settlement execution status cannot be changed again.",
                )
            call.execution_status = execution_status
            call.failure_code = failure_code
            return call

    async def mark_billing_unknown(
        self,
        request_id: str,
        *,
        execution_status: GenerationExecutionStatus,
        failure_code: str,
    ) -> GenerationCall:
        """Keep the full reservation when provider billing cannot be confirmed."""

        if execution_status == GenerationExecutionStatus.RESERVED:
            raise GenerationBudgetError("generation_invalid_transition", "An undispatched call cannot have unknown provider billing.")
        async with self._session_factory.begin() as session:
            call = await self._locked_call(session, request_id)
            if call is None:
                raise GenerationBudgetError("generation_call_missing", "Generation call was not found.")
            if call.billing_status != GenerationBillingStatus.RESERVED:
                raise GenerationBudgetError("generation_invalid_transition", "Only a reserved call can enter unknown billing.")
            if call.execution_status == GenerationExecutionStatus.RESERVED:
                raise GenerationBudgetError("generation_invalid_transition", "A call must be dispatched before billing can be unknown.")
            call.execution_status = execution_status
            call.billing_status = GenerationBillingStatus.UNKNOWN
            call.failure_code = failure_code
            return call

    async def release_confirmed_no_charge(
        self,
        request_id: str,
        *,
        provider_confirmation: str | None = None,
    ) -> GenerationCall:
        """Release a reservation only before dispatch or with explicit no-charge confirmation."""

        async with self._session_factory.begin() as session:
            call = await self._locked_call(session, request_id)
            if call is None:
                raise GenerationBudgetError("generation_call_missing", "Generation call was not found.")
            if call.billing_status == GenerationBillingStatus.UNKNOWN:
                raise GenerationBudgetError(
                    "generation_reconciliation_required",
                    "Unknown billing must be resolved through an auditable manual reconciliation.",
                )
            if call.billing_status in {GenerationBillingStatus.SETTLED, GenerationBillingStatus.RELEASED}:
                raise GenerationBudgetError("generation_invalid_transition", "A settled or released call cannot release budget.")
            dispatched = call.execution_status != GenerationExecutionStatus.RESERVED
            if dispatched and not (provider_confirmation and provider_confirmation.strip()):
                raise GenerationBudgetError(
                    "generation_charge_confirmation_required",
                    "A dispatched or unknown-billing call requires explicit provider no-charge confirmation.",
                )

            period = await self._locked_period(session, call.budget_period_id)
            if period.reserved_micro_usd < call.reserved_micro_usd:
                raise GenerationBudgetError("generation_budget_inconsistent", "Budget reservation is missing from the monthly ledger.")
            period.reserved_micro_usd -= call.reserved_micro_usd
            call.billing_status = GenerationBillingStatus.RELEASED
            return call

    async def reconcile_unknown_as_no_charge(
        self,
        request_id: str,
        *,
        operator_id: str,
        reconciliation_method: GenerationReconciliationMethod,
        reconciliation_reference: str,
        now: datetime | None = None,
    ) -> GenerationCall:
        """Release an unknown reservation only after a traceable manual no-charge determination."""

        reconciled_by, reference = _validate_reconciliation_audit(
            operator_id=operator_id,
            reconciliation_method=reconciliation_method,
            reconciliation_reference=reconciliation_reference,
        )
        async with self._session_factory.begin() as session:
            call = await self._locked_call(session, request_id)
            if call is None:
                raise GenerationBudgetError("generation_call_missing", "Generation call was not found.")
            if call.billing_status != GenerationBillingStatus.UNKNOWN:
                raise GenerationBudgetError(
                    "generation_invalid_transition",
                    "Only an unknown-billing generation call can be reconciled.",
                )
            if call.reconciliation_action is not None:
                raise GenerationBudgetError("generation_invalid_transition", "A reconciliation decision cannot be changed.")
            period = await self._locked_period(session, call.budget_period_id)
            if period.reserved_micro_usd < call.reserved_micro_usd:
                raise GenerationBudgetError("generation_budget_inconsistent", "Budget reservation is missing from the monthly ledger.")
            period.reserved_micro_usd -= call.reserved_micro_usd
            call.billing_status = GenerationBillingStatus.RELEASED
            call.reconciliation_action = GenerationReconciliationAction.CONFIRMED_NO_CHARGE
            call.reconciliation_method = reconciliation_method
            call.reconciliation_reference = reference
            call.reconciled_by = reconciled_by
            call.reconciled_at = now or datetime.now(timezone.utc)
            await session.flush()
            return call

    async def reconcile_unknown_as_charged(
        self,
        request_id: str,
        usage: GenerationUsage,
        *,
        operator_id: str,
        reconciliation_method: GenerationReconciliationMethod,
        reconciliation_reference: str,
        now: datetime | None = None,
    ) -> GenerationCall:
        """Settle an unknown reservation from complete usage and its frozen pricing snapshot."""

        reconciled_by, reference = _validate_reconciliation_audit(
            operator_id=operator_id,
            reconciliation_method=reconciliation_method,
            reconciliation_reference=reconciliation_reference,
        )
        async with self._session_factory.begin() as session:
            call = await self._locked_call(session, request_id)
            if call is None:
                raise GenerationBudgetError("generation_call_missing", "Generation call was not found.")
            if call.billing_status != GenerationBillingStatus.UNKNOWN:
                raise GenerationBudgetError(
                    "generation_invalid_transition",
                    "Only an unknown-billing generation call can be reconciled.",
                )
            if call.reconciliation_action is not None:
                raise GenerationBudgetError("generation_invalid_transition", "A reconciliation decision cannot be changed.")
            try:
                frozen_pricing_snapshot = _pricing_snapshot_from_metadata(call.pricing_snapshot)
                actual_micro_usd = calculate_generation_cost_micro_usd(usage, frozen_pricing_snapshot)
            except UsageIncompleteError as error:
                raise GenerationBudgetError(
                    "generation_usage_incomplete",
                    "Provider usage is incomplete; the reservation remains held pending reconciliation.",
                ) from error

            period = await self._locked_period(session, call.budget_period_id)
            if period.reserved_micro_usd < call.reserved_micro_usd:
                raise GenerationBudgetError("generation_budget_inconsistent", "Budget reservation is missing from the monthly ledger.")
            period.reserved_micro_usd -= call.reserved_micro_usd
            period.settled_micro_usd += actual_micro_usd
            call.actual_micro_usd = actual_micro_usd
            call.input_tokens = usage.prompt_tokens
            call.cached_input_tokens = usage.cached_input_tokens
            call.output_tokens = usage.completion_tokens
            call.reasoning_tokens = usage.reasoning_tokens
            call.billing_status = GenerationBillingStatus.SETTLED
            call.reconciliation_action = GenerationReconciliationAction.CONFIRMED_CHARGE
            call.reconciliation_method = reconciliation_method
            call.reconciliation_reference = reference
            call.reconciled_by = reconciled_by
            call.reconciled_at = now or datetime.now(timezone.utc)
            call.settled_at = call.reconciled_at
            if actual_micro_usd > call.reserved_micro_usd:
                call.failure_code = "generation_actual_cost_exceeded_reservation"
            await session.flush()
            return call
