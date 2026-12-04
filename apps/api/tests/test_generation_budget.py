import asyncio
import copy
from contextlib import AbstractAsyncContextManager
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.answering.generation_budget import (
    GenerationBudgetError,
    GenerationBudgetService,
    GenerationReservationRequest,
    singapore_period_start,
)
from app.answering.generation_pricing import (
    GenerationUsage,
    PricingSnapshot,
    SILICONFLOW_QWEN35_A3B_PRICING_V2026_12_01,
)
from app.db.models import (
    GenerationBillingStatus,
    GenerationBudgetPeriod,
    GenerationCall,
    GenerationExecutionStatus,
    GenerationReconciliationAction,
    GenerationReconciliationMethod,
)


PRICING = SILICONFLOW_QWEN35_A3B_PRICING_V2026_12_01


class FakeSession:
    """A local state holder that inspects lock-query construction without opening a database."""

    def __init__(self) -> None:
        self.calls: dict[str, GenerationCall] = {}
        self.periods_by_id: dict[object, GenerationBudgetPeriod] = {}
        self.periods_by_start: dict[object, GenerationBudgetPeriod] = {}
        self.lock_statements: list[object] = []
        self.fail_next_flush = False

    async def scalar(self, statement):
        self.lock_statements.append(statement)
        entity = statement.column_descriptions[0]["entity"]
        values = tuple(statement.compile().params.values())
        if entity is GenerationCall and "actual_micro_usd > generation_calls.reserved_micro_usd" in str(statement):
            return next(
                (
                    call.id
                    for call in self.calls.values()
                    if call.budget_period_id == values[0]
                    and call.actual_micro_usd is not None
                    and call.actual_micro_usd > call.reserved_micro_usd
                ),
                None,
            )
        if entity is GenerationCall:
            return self.calls.get(values[0])
        if entity is GenerationBudgetPeriod and values and isinstance(values[0], datetime):
            return self.periods_by_id.get(values[0])
        if entity is GenerationBudgetPeriod:
            return self.periods_by_start.get(values[0]) or self.periods_by_id.get(values[0])
        raise AssertionError(f"Unexpected scalar query: {statement}")

    def add(self, value) -> None:
        if value.id is None:
            value.id = uuid4()
        if isinstance(value, GenerationBudgetPeriod):
            self.periods_by_id[value.id] = value
            self.periods_by_start[value.period_start] = value
        elif isinstance(value, GenerationCall):
            self.calls[value.request_id] = value
        else:
            raise AssertionError(f"Unexpected entity: {type(value)}")

    async def flush(self) -> None:
        if self.fail_next_flush:
            self.fail_next_flush = False
            raise RuntimeError("synthetic transaction flush failure")
        return None


class FakeTransaction(AbstractAsyncContextManager[FakeSession]):
    def __init__(self, session: FakeSession) -> None:
        self.session = session
        self._calls_snapshot = None
        self._periods_by_id_snapshot = None
        self._periods_by_start_snapshot = None

    async def __aenter__(self) -> FakeSession:
        self._calls_snapshot = copy.deepcopy(self.session.calls)
        self._periods_by_id_snapshot = copy.deepcopy(self.session.periods_by_id)
        self._periods_by_start_snapshot = copy.deepcopy(self.session.periods_by_start)
        return self.session

    async def __aexit__(self, exc_type, exc, traceback) -> bool:
        if exc_type is not None:
            self.session.calls = self._calls_snapshot
            self.session.periods_by_id = self._periods_by_id_snapshot
            self.session.periods_by_start = self._periods_by_start_snapshot
        return False


class FakeSessionFactory:
    def __init__(self) -> None:
        self.session = FakeSession()

    def begin(self) -> FakeTransaction:
        return FakeTransaction(self.session)


def settings(**overrides: object):
    values = {
        "generation_available": True,
        "generation_provider": "siliconflow",
        "generation_model": "Qwen/Qwen3.5-35B-A3B",
        "generation_max_request_cost_usd": Decimal("0.005"),
        "generation_monthly_budget_usd": Decimal("5.00"),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def reservation(request_id: str = "request-1", cost: int = 5000) -> GenerationReservationRequest:
    return GenerationReservationRequest(
        request_id=request_id,
        prompt_version="grounded-generation-v1",
        reserved_micro_usd=cost,
        input_citation_ids=("CIT-TEST-001",),
        pricing_snapshot=PRICING,
    )


def service(factory: FakeSessionFactory, **setting_overrides: object) -> GenerationBudgetService:
    return GenerationBudgetService(factory, settings(**setting_overrides))  # type: ignore[arg-type]


def run(awaitable):
    return asyncio.run(awaitable)


def prepare_dispatched_call(factory: FakeSessionFactory, *, request_id: str = "request-1", cost: int = 5000):
    budget = service(factory)
    call = run(budget.reserve_generation_call(reservation(request_id, cost)))
    run(budget.mark_dispatched(call.request_id))
    return budget, call


def prepare_unknown_call(factory: FakeSessionFactory, *, request_id: str = "request-1", cost: int = 5000):
    budget, call = prepare_dispatched_call(factory, request_id=request_id, cost=cost)
    run(
        budget.mark_billing_unknown(
            call.request_id,
            execution_status=GenerationExecutionStatus.TIMEOUT,
            failure_code="provider_timeout",
        )
    )
    return budget, call


def test_reservation_creates_a_locked_monthly_ledger_and_reserved_call():
    factory = FakeSessionFactory()
    budget = service(factory)

    call = run(budget.reserve_generation_call(reservation(), now=datetime(2026, 12, 1, tzinfo=timezone.utc)))

    period = factory.session.periods_by_id[call.budget_period_id]
    assert call.execution_status == GenerationExecutionStatus.RESERVED
    assert call.billing_status == GenerationBillingStatus.RESERVED
    assert period.period_start.isoformat() == "2026-12-01"
    assert period.reserved_micro_usd == 5000
    assert all(statement._for_update_arg is not None for statement in factory.session.lock_statements)


def test_reservation_rejects_unavailable_runtime_insufficient_budget_and_excess_request_cost():
    factory = FakeSessionFactory()
    with pytest.raises(GenerationBudgetError, match="not enabled"):
        run(service(factory, generation_available=False).reserve_generation_call(reservation()))
    with pytest.raises(GenerationBudgetError, match="per-request"):
        run(service(factory).reserve_generation_call(reservation(cost=5001)))
    with pytest.raises(GenerationBudgetError, match="Monthly"):
        run(service(factory, generation_monthly_budget_usd=Decimal("0.005")).reserve_generation_call(reservation("a")))
        run(service(factory, generation_monthly_budget_usd=Decimal("0.005")).reserve_generation_call(reservation("b")))


def test_request_id_is_idempotent_without_double_reservation_and_rejects_parameter_conflicts():
    factory = FakeSessionFactory()
    budget = service(factory)
    call = run(budget.reserve_generation_call(reservation()))

    with pytest.raises(GenerationBudgetError) as duplicate:
        run(budget.reserve_generation_call(reservation()))
    with pytest.raises(GenerationBudgetError) as conflict:
        run(budget.reserve_generation_call(reservation(cost=4000)))

    period = factory.session.periods_by_id[call.budget_period_id]
    assert duplicate.value.code == "generation_request_already_reserved"
    assert conflict.value.code == "generation_request_id_conflict"
    assert period.reserved_micro_usd == 5000


def test_settlement_records_usage_releases_unused_reservation_and_preserves_independent_statuses():
    factory = FakeSessionFactory()
    budget, call = prepare_dispatched_call(factory)

    settled = run(
        budget.settle_generation_call(
            call.request_id,
            GenerationUsage(prompt_tokens=8000, cached_input_tokens=0, completion_tokens=1000),
            PRICING,
            provider_request_id="provider-request-1",
            latency_ms=123,
        )
    )

    period = factory.session.periods_by_id[call.budget_period_id]
    assert settled.actual_micro_usd == 3720
    assert settled.execution_status == GenerationExecutionStatus.SUCCEEDED
    assert settled.billing_status == GenerationBillingStatus.SETTLED
    assert settled.provider_request_id == "provider-request-1"
    assert period.reserved_micro_usd == 0
    assert period.settled_micro_usd == 3720


def test_validator_rejection_still_settles_known_provider_usage_and_cannot_settle_twice():
    factory = FakeSessionFactory()
    budget, call = prepare_dispatched_call(factory)
    settled = run(
        budget.settle_generation_call(
            call.request_id,
            GenerationUsage(prompt_tokens=1, completion_tokens=1),
            PRICING,
            execution_status=GenerationExecutionStatus.VALIDATION_REJECTED,
        )
    )

    assert settled.execution_status == GenerationExecutionStatus.VALIDATION_REJECTED
    assert settled.billing_status == GenerationBillingStatus.SETTLED
    with pytest.raises(GenerationBudgetError, match="cannot be settled again"):
        run(budget.settle_generation_call(call.request_id, GenerationUsage(prompt_tokens=1, completion_tokens=1), PRICING))


def test_post_settlement_rejection_updates_only_execution_audit_status_once():
    factory = FakeSessionFactory()
    budget, call = prepare_dispatched_call(factory)
    settled = run(
        budget.settle_generation_call(
            call.request_id,
            GenerationUsage(prompt_tokens=1, completion_tokens=1),
            PRICING,
        )
    )
    actual_cost = settled.actual_micro_usd
    period = factory.session.periods_by_id[call.budget_period_id]
    settled_total = period.settled_micro_usd

    rejected = run(
        budget.mark_post_settlement_execution_status(
            call.request_id,
            execution_status=GenerationExecutionStatus.VALIDATION_REJECTED,
            failure_code="generation_invalid_citation",
        )
    )

    assert rejected.execution_status == GenerationExecutionStatus.VALIDATION_REJECTED
    assert rejected.billing_status == GenerationBillingStatus.SETTLED
    assert rejected.actual_micro_usd == actual_cost
    assert period.settled_micro_usd == settled_total
    with pytest.raises(GenerationBudgetError, match="cannot be changed again"):
        run(
            budget.mark_post_settlement_execution_status(
                call.request_id,
                execution_status=GenerationExecutionStatus.INVALID_RESPONSE,
                failure_code="generation_invalid_json",
            )
        )


def test_settlement_requires_the_pricing_snapshot_frozen_during_reservation():
    factory = FakeSessionFactory()
    budget, call = prepare_dispatched_call(factory)
    changed_snapshot = PricingSnapshot(
        provider=PRICING.provider,
        model=PRICING.model,
        currency=PRICING.currency,
        standard_input_price_per_million=Decimal("0.25"),
        cached_input_price_per_million=PRICING.cached_input_price_per_million,
        output_price_per_million=PRICING.output_price_per_million,
        pricing_version="changed-test-price",
        verified_at=PRICING.verified_at,
        source_url=PRICING.source_url,
    )

    with pytest.raises(GenerationBudgetError) as error:
        run(budget.settle_generation_call(call.request_id, GenerationUsage(prompt_tokens=1, completion_tokens=1), changed_snapshot))

    assert error.value.code == "generation_pricing_snapshot_mismatch"


def test_incomplete_usage_moves_a_dispatched_call_to_unknown_without_releasing_budget():
    factory = FakeSessionFactory()
    budget, call = prepare_dispatched_call(factory)

    with pytest.raises(GenerationBudgetError) as error:
        run(budget.settle_generation_call(call.request_id, GenerationUsage(prompt_tokens=10), PRICING))

    period = factory.session.periods_by_id[call.budget_period_id]
    assert error.value.code == "generation_usage_incomplete"
    assert call.billing_status == GenerationBillingStatus.UNKNOWN
    assert call.failure_code == "provider_usage_incomplete"
    assert period.reserved_micro_usd == 5000


def test_timeout_or_network_uncertainty_keeps_full_reservation_and_requires_auditable_reconciliation_to_release():
    factory = FakeSessionFactory()
    budget, call = prepare_dispatched_call(factory)
    unknown = run(
        budget.mark_billing_unknown(
            call.request_id,
            execution_status=GenerationExecutionStatus.TIMEOUT,
            failure_code="provider_timeout",
        )
    )

    with pytest.raises(GenerationBudgetError) as error:
        run(budget.release_confirmed_no_charge(call.request_id, provider_confirmation="free-text-is-not-enough"))
    released = run(
        budget.reconcile_unknown_as_no_charge(
            call.request_id,
            operator_id="ops-001",
            reconciliation_method=GenerationReconciliationMethod.PROVIDER_SUPPORT_CONFIRMATION,
            reconciliation_reference="SUPPORT-TEST-001",
        )
    )

    assert unknown.billing_status == GenerationBillingStatus.UNKNOWN
    assert error.value.code == "generation_reconciliation_required"
    assert released.billing_status == GenerationBillingStatus.RELEASED
    assert released.reconciliation_action == GenerationReconciliationAction.CONFIRMED_NO_CHARGE
    assert released.reconciliation_method == GenerationReconciliationMethod.PROVIDER_SUPPORT_CONFIRMATION
    assert released.reconciliation_reference == "SUPPORT-TEST-001"
    assert released.reconciled_by == "ops-001"
    assert released.reconciled_at is not None
    assert released.execution_status == GenerationExecutionStatus.TIMEOUT
    assert factory.session.periods_by_id[call.budget_period_id].reserved_micro_usd == 0
    with pytest.raises(GenerationBudgetError, match="unknown-billing"):
        run(
            budget.reconcile_unknown_as_no_charge(
                call.request_id,
                operator_id="ops-002",
                reconciliation_method=GenerationReconciliationMethod.PROVIDER_CONSOLE,
                reconciliation_reference="CONSOLE-TEST-002",
            )
        )


def test_unknown_billing_can_be_reconciled_as_charged_with_complete_usage_and_frozen_pricing():
    factory = FakeSessionFactory()
    budget, call = prepare_unknown_call(factory)

    settled = run(
        budget.reconcile_unknown_as_charged(
            call.request_id,
            GenerationUsage(prompt_tokens=8000, cached_input_tokens=0, completion_tokens=1000),
            operator_id="ops-001",
            reconciliation_method=GenerationReconciliationMethod.PROVIDER_INVOICE,
            reconciliation_reference="INVOICE-TEST-001",
        )
    )

    period = factory.session.periods_by_id[call.budget_period_id]
    assert settled.billing_status == GenerationBillingStatus.SETTLED
    assert settled.execution_status == GenerationExecutionStatus.TIMEOUT
    assert settled.actual_micro_usd == 3720
    assert settled.input_tokens == 8000
    assert settled.output_tokens == 1000
    assert settled.reconciliation_action == GenerationReconciliationAction.CONFIRMED_CHARGE
    assert settled.reconciliation_method == GenerationReconciliationMethod.PROVIDER_INVOICE
    assert settled.reconciliation_reference == "INVOICE-TEST-001"
    assert settled.settled_at == settled.reconciled_at
    assert period.reserved_micro_usd == 0
    assert period.settled_micro_usd == 3720


@pytest.mark.parametrize(
    ("operator_id", "method", "reference"),
    [
        ("", GenerationReconciliationMethod.PROVIDER_CONSOLE, "CONSOLE-TEST-001"),
        ("ops-001", None, "CONSOLE-TEST-001"),
        ("ops-001", GenerationReconciliationMethod.PROVIDER_CONSOLE, ""),
        ("x" * 101, GenerationReconciliationMethod.PROVIDER_CONSOLE, "CONSOLE-TEST-001"),
        ("ops-001", GenerationReconciliationMethod.PROVIDER_CONSOLE, "x" * 201),
    ],
)
def test_unknown_billing_reconciliation_requires_bounded_operator_method_and_reference(operator_id, method, reference):
    factory = FakeSessionFactory()
    budget, call = prepare_unknown_call(factory)

    with pytest.raises(GenerationBudgetError) as error:
        run(
            budget.reconcile_unknown_as_no_charge(
                call.request_id,
                operator_id=operator_id,
                reconciliation_method=method,
                reconciliation_reference=reference,
            )
        )

    assert error.value.code == "generation_invalid_reconciliation"
    assert call.billing_status == GenerationBillingStatus.UNKNOWN
    assert factory.session.periods_by_id[call.budget_period_id].reserved_micro_usd == 5000


def test_unknown_billing_reconciliation_rejects_incomplete_usage_without_releasing_budget():
    factory = FakeSessionFactory()
    budget, call = prepare_unknown_call(factory)

    with pytest.raises(GenerationBudgetError) as error:
        run(
            budget.reconcile_unknown_as_charged(
                call.request_id,
                GenerationUsage(prompt_tokens=100),
                operator_id="ops-001",
                reconciliation_method=GenerationReconciliationMethod.PROVIDER_CONSOLE,
                reconciliation_reference="CONSOLE-TEST-001",
            )
        )

    assert error.value.code == "generation_usage_incomplete"
    assert call.billing_status == GenerationBillingStatus.UNKNOWN
    assert factory.session.periods_by_id[call.budget_period_id].reserved_micro_usd == 5000


@pytest.mark.parametrize("lifecycle", ["reserved", "settled", "released"])
def test_non_unknown_calls_cannot_be_manually_reconciled(lifecycle):
    factory = FakeSessionFactory()
    budget, call = prepare_dispatched_call(factory)
    if lifecycle == "settled":
        run(budget.settle_generation_call(call.request_id, GenerationUsage(prompt_tokens=1, completion_tokens=1), PRICING))
    elif lifecycle == "released":
        run(budget.release_confirmed_no_charge(call.request_id, provider_confirmation="pre-dispatch-not-applicable"))
    else:
        call.execution_status = GenerationExecutionStatus.RESERVED
        call.billing_status = GenerationBillingStatus.RESERVED

    with pytest.raises(GenerationBudgetError, match="Only an unknown-billing"):
        run(
            budget.reconcile_unknown_as_no_charge(
                call.request_id,
                operator_id="ops-001",
                reconciliation_method=GenerationReconciliationMethod.PROVIDER_CONSOLE,
                reconciliation_reference="CONSOLE-TEST-001",
            )
        )


def test_reconciliation_flush_failure_rolls_back_call_and_monthly_ledger():
    factory = FakeSessionFactory()
    budget, call = prepare_unknown_call(factory)
    factory.session.fail_next_flush = True

    with pytest.raises(RuntimeError, match="synthetic transaction flush failure"):
        run(
            budget.reconcile_unknown_as_charged(
                call.request_id,
                GenerationUsage(prompt_tokens=8000, cached_input_tokens=0, completion_tokens=1000),
                operator_id="ops-001",
                reconciliation_method=GenerationReconciliationMethod.PROVIDER_INVOICE,
                reconciliation_reference="INVOICE-TEST-001",
            )
        )

    persisted_call = factory.session.calls[call.request_id]
    period = factory.session.periods_by_id[call.budget_period_id]
    assert persisted_call.billing_status == GenerationBillingStatus.UNKNOWN
    assert persisted_call.reconciliation_action is None
    assert persisted_call.actual_micro_usd is None
    assert period.reserved_micro_usd == 5000
    assert period.settled_micro_usd == 0


def test_actual_cost_over_reservation_is_recorded_truthfully_and_blocks_future_reservations():
    factory = FakeSessionFactory()
    budget, call = prepare_dispatched_call(factory)
    settled = run(
        budget.settle_generation_call(
            call.request_id,
            GenerationUsage(prompt_tokens=0, completion_tokens=3000),
            PRICING,
        )
    )

    assert settled.actual_micro_usd == 5400
    assert settled.failure_code == "generation_actual_cost_exceeded_reservation"
    with pytest.raises(GenerationBudgetError) as error:
        run(budget.reserve_generation_call(reservation("future-request")))
    assert error.value.code == "generation_budget_overrun_locked"


def test_singapore_month_boundary_uses_local_calendar_not_server_utc_date():
    assert singapore_period_start(datetime(2026, 11, 30, 16, 0, tzinfo=timezone.utc)).isoformat() == "2026-12-01"
    assert singapore_period_start(datetime(2026, 12, 31, 15, 59, tzinfo=timezone.utc)).isoformat() == "2026-12-01"
    assert singapore_period_start(datetime(2026, 12, 31, 16, 0, tzinfo=timezone.utc)).isoformat() == "2027-01-01"


def test_budget_service_never_reads_api_key_or_calls_network():
    factory = FakeSessionFactory()
    budget = service(factory)

    run(budget.reserve_generation_call(reservation()))

    assert not hasattr(budget._settings, "generation_api_key")
    assert factory.session.calls
