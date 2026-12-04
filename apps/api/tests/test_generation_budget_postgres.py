"""Opt-in PostgreSQL integration tests for generation budget lifecycle locking.

These tests never use the project's normal test database harness. They require a
separately provisioned database with migration 0012 already applied. Collection
without the dedicated URL and explicit opt-in switch skips every integration test.
"""

import asyncio
import json
import os
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.answering.generation_budget import (
    GenerationBudgetError,
    GenerationBudgetService,
    GenerationReservationRequest,
)
from app.answering.generation_orchestrator import (
    BudgetedGenerationError,
    BudgetedGroundedGenerationOrchestrator,
    FakeBudgetedGenerationProvider,
    GenerationProviderResult,
    GenerationProviderTimeout,
    GenerationThinkingPolicy,
)
from app.answering.generation_pricing import (
    GenerationUsage,
    SILICONFLOW_QWEN35_A3B_PRICING_V2026_12_01,
)
from app.answering.generator import GenerationError
from app.answering.generation_validator import GenerationValidationError
from app.db.models import (
    GenerationBillingStatus,
    GenerationBudgetPeriod,
    GenerationCall,
    GenerationExecutionStatus,
    GenerationReconciliationAction,
    GenerationReconciliationMethod,
)
from app.schemas.generation import GenerationEvidence, GenerationRequest


GENERATION_TEST_DATABASE_ENV = "GENERATION_TEST_DATABASE_URL"
GENERATION_TEST_RUN_ENV = "RUN_GENERATION_POSTGRES_INTEGRATION_TESTS"
GENERATION_TEST_DATABASE_NAME = "medical_rag_generation_test"
PRICING = SILICONFLOW_QWEN35_A3B_PRICING_V2026_12_01
TEST_NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _generation_test_database_url() -> str:
    """Return an explicitly opted-in, isolated PostgreSQL URL or skip safely."""

    database_url = os.environ.get(GENERATION_TEST_DATABASE_ENV)
    if not database_url:
        pytest.skip(f"{GENERATION_TEST_DATABASE_ENV} is not configured")

    parsed = make_url(database_url)
    if parsed.drivername != "postgresql+asyncpg" or parsed.database != GENERATION_TEST_DATABASE_NAME:
        raise RuntimeError(
            "Generation PostgreSQL integration tests require a postgresql+asyncpg URL "
            f"for the dedicated {GENERATION_TEST_DATABASE_NAME!r} database."
        )
    if os.environ.get(GENERATION_TEST_RUN_ENV) != "1":
        pytest.skip(f"set {GENERATION_TEST_RUN_ENV}=1 to opt in to PostgreSQL integration tests")
    return database_url


@pytest.fixture
async def generation_postgres_engine() -> AsyncEngine:
    """Connect only after URL/name validation and explicit operator opt-in."""

    engine = create_async_engine(_generation_test_database_url(), pool_pre_ping=True)
    try:
        async with engine.connect() as connection:
            required_tables = await connection.execute(
                text(
                    "SELECT to_regclass('public.generation_budget_periods'), "
                    "to_regclass('public.generation_calls')"
                )
            )
            period_table, calls_table = required_tables.one()
        if period_table is None or calls_table is None:
            raise RuntimeError(
                "The dedicated generation test database must be provisioned with migration "
                "0012_generation_reconciliation before these tests run. This test suite never runs migrations."
            )
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def generation_session_factory(generation_postgres_engine: AsyncEngine):
    """Keep test data isolated to the two generation budget tables."""

    async with generation_postgres_engine.begin() as connection:
        await connection.execute(text("TRUNCATE TABLE generation_calls, generation_budget_periods"))
    factory = async_sessionmaker(generation_postgres_engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        async with generation_postgres_engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE generation_calls, generation_budget_periods"))


def _settings(*, monthly_budget: Decimal = Decimal("5.00")) -> SimpleNamespace:
    return SimpleNamespace(
        generation_available=True,
        generation_provider="siliconflow",
        generation_model="Qwen/Qwen3.5-35B-A3B",
        generation_max_request_cost_usd=Decimal("0.005"),
        generation_monthly_budget_usd=monthly_budget,
    )


def _service(session_factory, *, monthly_budget: Decimal = Decimal("5.00")) -> GenerationBudgetService:
    return GenerationBudgetService(session_factory, _settings(monthly_budget=monthly_budget))


def _reservation(request_id: str, *, reserved_micro_usd: int = 5000) -> GenerationReservationRequest:
    return GenerationReservationRequest(
        request_id=request_id,
        prompt_version="grounded-generation-v1",
        reserved_micro_usd=reserved_micro_usd,
        input_citation_ids=("CIT-SYNTHETIC-001",),
        pricing_snapshot=PRICING,
    )


async def _seed_period(session_factory, *, period_start=TEST_NOW.date(), budget_limit_micro_usd: int = 5000) -> None:
    async with session_factory.begin() as session:
        session.add(
            GenerationBudgetPeriod(
                period_start=period_start,
                timezone="Asia/Singapore",
                budget_limit_micro_usd=budget_limit_micro_usd,
                settled_micro_usd=0,
                reserved_micro_usd=0,
            )
        )


async def _period(session_factory, period_start=TEST_NOW.date()) -> GenerationBudgetPeriod:
    async with session_factory() as session:
        result = await session.scalar(
            select(GenerationBudgetPeriod).where(GenerationBudgetPeriod.period_start == period_start)
        )
    assert result is not None
    return result


async def _call_count(session_factory) -> int:
    async with session_factory() as session:
        return (await session.scalar(select(func.count()).select_from(GenerationCall))) or 0


async def _call(session_factory, request_id: str) -> GenerationCall:
    async with session_factory() as session:
        result = await session.scalar(select(GenerationCall).where(GenerationCall.request_id == request_id))
    assert result is not None
    return result


async def _period_for_call(session_factory, call: GenerationCall) -> GenerationBudgetPeriod:
    async with session_factory() as session:
        result = await session.scalar(select(GenerationBudgetPeriod).where(GenerationBudgetPeriod.id == call.budget_period_id))
    assert result is not None
    return result


async def _unknown_call(session_factory, request_id: str) -> tuple[GenerationBudgetService, GenerationCall]:
    """Create a dispatched call whose provider charge cannot yet be determined."""

    budget = _service(session_factory)
    call = await budget.reserve_generation_call(_reservation(request_id), now=TEST_NOW)
    await budget.mark_dispatched(call.request_id, now=TEST_NOW)
    await budget.mark_billing_unknown(
        call.request_id,
        execution_status=GenerationExecutionStatus.TIMEOUT,
        failure_code="synthetic-timeout",
    )
    return budget, call


def _generation_request() -> GenerationRequest:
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


def _answered_response(*, text: str = "合成资料包含一项可回查事实。", citation_id: str = "CIT-TEST-001") -> str:
    return json.dumps(
        {"status": "answered", "claims": [{"text": text, "citation_ids": [citation_id]}]},
        ensure_ascii=False,
    )


def _provider_result(
    raw_content: str,
    *,
    usage: GenerationUsage | None = GenerationUsage(prompt_tokens=8000, cached_input_tokens=0, completion_tokens=1000),
) -> GenerationProviderResult:
    return GenerationProviderResult(
        raw_content=raw_content,
        usage=usage,
        pricing_snapshot=PRICING,
        provider_request_id="synthetic-postgres-provider-request",
        latency_ms=12,
        trace_id="synthetic-postgres-trace",
    )


def _orchestrator(session_factory, provider, *, monthly_budget: Decimal = Decimal("5.00")):
    class ExactTokenCounter:
        def count_messages(self, *, model, messages) -> int:
            return 7968

    return BudgetedGroundedGenerationOrchestrator(
        provider,
        _service(session_factory, monthly_budget=monthly_budget),
        PRICING,
        SimpleNamespace(
            generation_model="Qwen/Qwen3.5-35B-A3B",
            generation_max_input_tokens=8000,
            generation_max_output_tokens=1000,
            generation_max_request_cost_usd=Decimal("0.005"),
        ),
        token_counter=ExactTokenCounter(),
        thinking_policy=GenerationThinkingPolicy(
            model="Qwen/Qwen3.5-35B-A3B",
            status="verified",
            max_billable_output_tokens=1000,
        ),
    )


async def _assert_call_and_ledger_consistent(session_factory, request_id: str) -> tuple[GenerationCall, GenerationBudgetPeriod]:
    call = await _call(session_factory, request_id)
    period = await _period_for_call(session_factory, call)
    async with session_factory() as session:
        calls = list(
            (
                await session.scalars(
                    select(GenerationCall).where(GenerationCall.budget_period_id == period.id)
                )
            ).all()
        )
    assert period.reserved_micro_usd == sum(
        item.reserved_micro_usd
        for item in calls
        if item.billing_status in {GenerationBillingStatus.RESERVED, GenerationBillingStatus.UNKNOWN}
    )
    assert period.settled_micro_usd == sum(
        item.actual_micro_usd or 0
        for item in calls
        if item.billing_status == GenerationBillingStatus.SETTLED
    )
    if call.billing_status == GenerationBillingStatus.SETTLED:
        assert call.actual_micro_usd is not None
    elif call.billing_status == GenerationBillingStatus.UNKNOWN:
        assert call.actual_micro_usd is None
    return call, period


def test_generation_postgres_url_rejects_the_normal_test_database(monkeypatch):
    monkeypatch.setenv(GENERATION_TEST_DATABASE_ENV, "postgresql+asyncpg://user:secret@localhost:5432/medical_rag_test")
    monkeypatch.setenv(GENERATION_TEST_RUN_ENV, "1")

    with pytest.raises(RuntimeError, match=GENERATION_TEST_DATABASE_NAME):
        _generation_test_database_url()


def test_generation_postgres_url_requires_explicit_opt_in(monkeypatch):
    monkeypatch.setenv(
        GENERATION_TEST_DATABASE_ENV,
        f"postgresql+asyncpg://user:secret@localhost:5432/{GENERATION_TEST_DATABASE_NAME}",
    )
    monkeypatch.delenv(GENERATION_TEST_RUN_ENV, raising=False)

    with pytest.raises(pytest.skip.Exception):
        _generation_test_database_url()


async def test_postgres_row_lock_allows_only_one_competing_full_budget_reservation(generation_session_factory):
    """Two independent transactions must not reserve the same 5,000 micro USD twice."""

    await _seed_period(generation_session_factory)
    first = _service(generation_session_factory, monthly_budget=Decimal("0.005"))
    second = _service(generation_session_factory, monthly_budget=Decimal("0.005"))
    start = asyncio.Event()

    async def reserve(service: GenerationBudgetService, request_id: str):
        await start.wait()
        try:
            return await service.reserve_generation_call(_reservation(request_id), now=TEST_NOW)
        except GenerationBudgetError as error:
            return error

    contenders = [
        asyncio.create_task(reserve(first, "postgres-race-first")),
        asyncio.create_task(reserve(second, "postgres-race-second")),
    ]
    start.set()
    results = await asyncio.gather(*contenders)

    assert sum(isinstance(result, GenerationCall) for result in results) == 1
    failures = [result for result in results if isinstance(result, GenerationBudgetError)]
    assert len(failures) == 1
    assert failures[0].code == "generation_budget_exceeded"
    assert (await _period(generation_session_factory)).reserved_micro_usd == 5000
    assert await _call_count(generation_session_factory) == 1


async def test_postgres_unique_request_id_prevents_concurrent_duplicate_reservations(generation_session_factory):
    """The database unique constraint closes the race after both callers see no call."""

    await _seed_period(generation_session_factory, budget_limit_micro_usd=10_000)
    first = _service(generation_session_factory)
    second = _service(generation_session_factory)
    start = asyncio.Event()

    async def reserve(service: GenerationBudgetService):
        await start.wait()
        try:
            return await service.reserve_generation_call(_reservation("postgres-duplicate"), now=TEST_NOW)
        except GenerationBudgetError as error:
            return error

    contenders = [asyncio.create_task(reserve(first)), asyncio.create_task(reserve(second))]
    start.set()
    results = await asyncio.gather(*contenders)

    assert sum(isinstance(result, GenerationCall) for result in results) == 1
    failures = [result for result in results if isinstance(result, GenerationBudgetError)]
    assert len(failures) == 1
    assert failures[0].code in {"generation_request_already_reserved", "generation_reservation_conflict"}
    assert await _call_count(generation_session_factory) == 1
    assert (await _period(generation_session_factory)).reserved_micro_usd == 5000


async def test_postgres_call_insert_failure_rolls_back_the_ledger_update(generation_session_factory):
    """A database-rejected GenerationCall cannot leave a reserved balance behind."""

    await _seed_period(generation_session_factory)
    budget = _service(generation_session_factory)

    with pytest.raises(DBAPIError):
        await budget.reserve_generation_call(_reservation("x" * 101), now=TEST_NOW)

    assert (await _period(generation_session_factory)).reserved_micro_usd == 0
    assert await _call_count(generation_session_factory) == 0
    await budget.reserve_generation_call(_reservation("postgres-recovered"), now=TEST_NOW)
    assert (await _period(generation_session_factory)).reserved_micro_usd == 5000


async def test_postgres_ledger_update_failure_rolls_back_the_call_insert(generation_postgres_engine, generation_session_factory):
    """A test-only PostgreSQL trigger verifies both writes share one transaction."""

    await _seed_period(generation_session_factory)
    budget = _service(generation_session_factory)
    async with generation_postgres_engine.begin() as connection:
        await connection.execute(
            text(
                "CREATE FUNCTION fail_generation_budget_period_update() RETURNS trigger "
                "LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'test budget update failure'; END; $$"
            )
        )
        await connection.execute(
            text(
                "CREATE TRIGGER generation_budget_period_update_failure "
                "BEFORE UPDATE ON generation_budget_periods "
                "FOR EACH ROW EXECUTE FUNCTION fail_generation_budget_period_update()"
            )
        )
    try:
        with pytest.raises(DBAPIError):
            await budget.reserve_generation_call(_reservation("postgres-ledger-failure"), now=TEST_NOW)
    finally:
        async with generation_postgres_engine.begin() as connection:
            await connection.execute(text("DROP TRIGGER IF EXISTS generation_budget_period_update_failure ON generation_budget_periods"))
            await connection.execute(text("DROP FUNCTION IF EXISTS fail_generation_budget_period_update()"))

    assert (await _period(generation_session_factory)).reserved_micro_usd == 0
    assert await _call_count(generation_session_factory) == 0


async def test_postgres_settlement_releases_the_excess_reservation(generation_session_factory):
    budget = _service(generation_session_factory)
    call = await budget.reserve_generation_call(_reservation("postgres-settle"), now=TEST_NOW)
    await budget.mark_dispatched(call.request_id, now=TEST_NOW)

    settled = await budget.settle_generation_call(
        call.request_id,
        GenerationUsage(prompt_tokens=8000, cached_input_tokens=0, completion_tokens=1000),
        PRICING,
        provider_request_id="synthetic-provider-request",
        now=TEST_NOW,
    )

    period = await _period(generation_session_factory)
    assert settled.actual_micro_usd == 3720
    assert settled.billing_status == GenerationBillingStatus.SETTLED
    assert period.reserved_micro_usd == 0
    assert period.settled_micro_usd == 3720


async def test_postgres_unknown_billing_retains_reservation_until_auditable_reconciliation(
    generation_session_factory,
):
    budget = _service(generation_session_factory)
    call = await budget.reserve_generation_call(_reservation("postgres-unknown"), now=TEST_NOW)
    await budget.mark_dispatched(call.request_id, now=TEST_NOW)
    unknown = await budget.mark_billing_unknown(
        call.request_id,
        execution_status=GenerationExecutionStatus.TIMEOUT,
        failure_code="synthetic-timeout",
    )

    with pytest.raises(GenerationBudgetError) as release_error:
        await budget.release_confirmed_no_charge(call.request_id, provider_confirmation="free-text-is-not-enough")

    assert unknown.billing_status == GenerationBillingStatus.UNKNOWN
    assert release_error.value.code == "generation_reconciliation_required"
    assert (await _period(generation_session_factory)).reserved_micro_usd == 5000

    released = await budget.reconcile_unknown_as_no_charge(
        call.request_id,
        operator_id="ops-postgres-001",
        reconciliation_method=GenerationReconciliationMethod.PROVIDER_SUPPORT_CONFIRMATION,
        reconciliation_reference="SUPPORT-POSTGRES-001",
    )
    assert released.billing_status == GenerationBillingStatus.RELEASED
    assert released.reconciliation_action == GenerationReconciliationAction.CONFIRMED_NO_CHARGE
    assert released.execution_status == GenerationExecutionStatus.TIMEOUT
    with pytest.raises(GenerationBudgetError, match="Only an unknown-billing"):
        await budget.reconcile_unknown_as_no_charge(
            call.request_id,
            operator_id="ops-postgres-002",
            reconciliation_method=GenerationReconciliationMethod.PROVIDER_CONSOLE,
            reconciliation_reference="CONSOLE-POSTGRES-002",
        )


async def test_postgres_unknown_billing_can_be_reconciled_as_charged_with_frozen_pricing(
    generation_session_factory,
):
    budget, call = await _unknown_call(generation_session_factory, "postgres-reconcile-charged")

    settled = await budget.reconcile_unknown_as_charged(
        call.request_id,
        GenerationUsage(prompt_tokens=8000, cached_input_tokens=0, completion_tokens=1000),
        operator_id="ops-postgres-charged",
        reconciliation_method=GenerationReconciliationMethod.PROVIDER_INVOICE,
        reconciliation_reference="INVOICE-POSTGRES-001",
        now=TEST_NOW,
    )

    persisted, period = await _assert_call_and_ledger_consistent(
        generation_session_factory, "postgres-reconcile-charged"
    )
    assert settled.billing_status == GenerationBillingStatus.SETTLED
    assert persisted.execution_status == GenerationExecutionStatus.TIMEOUT
    assert persisted.actual_micro_usd == 3720
    assert persisted.input_tokens == 8000
    assert persisted.cached_input_tokens == 0
    assert persisted.output_tokens == 1000
    assert persisted.reasoning_tokens is None
    assert persisted.reconciliation_action == GenerationReconciliationAction.CONFIRMED_CHARGE
    assert persisted.reconciliation_method == GenerationReconciliationMethod.PROVIDER_INVOICE
    assert persisted.reconciliation_reference == "INVOICE-POSTGRES-001"
    assert persisted.reconciled_by == "ops-postgres-charged"
    assert persisted.reconciled_at == TEST_NOW
    assert persisted.settled_at == TEST_NOW
    assert period.reserved_micro_usd == 0
    assert period.settled_micro_usd == 3720


@pytest.mark.parametrize(
    ("operator_id", "method", "reference"),
    [
        ("", GenerationReconciliationMethod.PROVIDER_CONSOLE, "CONSOLE-POSTGRES-001"),
        ("ops-postgres", None, "CONSOLE-POSTGRES-001"),
        ("ops-postgres", "unsupported-method", "CONSOLE-POSTGRES-001"),
        ("ops-postgres", GenerationReconciliationMethod.PROVIDER_CONSOLE, ""),
    ],
)
async def test_postgres_reconciliation_rejects_invalid_audit_metadata(
    generation_session_factory,
    operator_id,
    method,
    reference,
):
    budget, call = await _unknown_call(generation_session_factory, f"postgres-invalid-audit-{operator_id or 'blank'}-{reference or 'blank'}")

    with pytest.raises(GenerationBudgetError) as error:
        await budget.reconcile_unknown_as_no_charge(
            call.request_id,
            operator_id=operator_id,
            reconciliation_method=method,
            reconciliation_reference=reference,
        )

    persisted, period = await _assert_call_and_ledger_consistent(generation_session_factory, call.request_id)
    assert error.value.code == "generation_invalid_reconciliation"
    assert persisted.billing_status == GenerationBillingStatus.UNKNOWN
    assert persisted.reconciliation_action is None
    assert period.reserved_micro_usd == 5000


async def test_postgres_reconciliation_rejects_incomplete_usage_and_non_unknown_calls(generation_session_factory):
    budget, unknown = await _unknown_call(generation_session_factory, "postgres-reconcile-incomplete")
    with pytest.raises(GenerationBudgetError) as usage_error:
        await budget.reconcile_unknown_as_charged(
            unknown.request_id,
            GenerationUsage(prompt_tokens=1),
            operator_id="ops-postgres",
            reconciliation_method=GenerationReconciliationMethod.PROVIDER_CONSOLE,
            reconciliation_reference="CONSOLE-POSTGRES-INCOMPLETE",
        )
    persisted_unknown, period = await _assert_call_and_ledger_consistent(
        generation_session_factory, unknown.request_id
    )
    assert usage_error.value.code == "generation_usage_incomplete"
    assert persisted_unknown.billing_status == GenerationBillingStatus.UNKNOWN
    assert period.reserved_micro_usd == 5000

    reserved = await budget.reserve_generation_call(_reservation("postgres-reconcile-reserved"), now=TEST_NOW)
    with pytest.raises(GenerationBudgetError, match="Only an unknown-billing"):
        await budget.reconcile_unknown_as_no_charge(
            reserved.request_id,
            operator_id="ops-postgres",
            reconciliation_method=GenerationReconciliationMethod.PROVIDER_CONSOLE,
            reconciliation_reference="CONSOLE-POSTGRES-RESERVED",
        )

    settled = await budget.reserve_generation_call(_reservation("postgres-reconcile-settled"), now=TEST_NOW)
    await budget.mark_dispatched(settled.request_id, now=TEST_NOW)
    await budget.settle_generation_call(
        settled.request_id,
        GenerationUsage(prompt_tokens=1, completion_tokens=1),
        PRICING,
        now=TEST_NOW,
    )
    with pytest.raises(GenerationBudgetError, match="Only an unknown-billing"):
        await budget.reconcile_unknown_as_no_charge(
            settled.request_id,
            operator_id="ops-postgres",
            reconciliation_method=GenerationReconciliationMethod.PROVIDER_CONSOLE,
            reconciliation_reference="CONSOLE-POSTGRES-SETTLED",
        )

    released_budget, released = await _unknown_call(generation_session_factory, "postgres-reconcile-released")
    await released_budget.reconcile_unknown_as_no_charge(
        released.request_id,
        operator_id="ops-postgres",
        reconciliation_method=GenerationReconciliationMethod.PROVIDER_CONSOLE,
        reconciliation_reference="CONSOLE-POSTGRES-RELEASED-ONCE",
    )
    with pytest.raises(GenerationBudgetError, match="Only an unknown-billing"):
        await released_budget.reconcile_unknown_as_no_charge(
            released.request_id,
            operator_id="ops-postgres",
            reconciliation_method=GenerationReconciliationMethod.PROVIDER_CONSOLE,
            reconciliation_reference="CONSOLE-POSTGRES-RELEASED-TWICE",
        )


async def test_postgres_concurrent_unknown_reconciliation_releases_only_once(generation_session_factory):
    first, call = await _unknown_call(generation_session_factory, "postgres-reconcile-race")
    second = _service(generation_session_factory)
    start = asyncio.Event()

    async def reconcile(service: GenerationBudgetService, reference: str):
        await start.wait()
        try:
            return await service.reconcile_unknown_as_no_charge(
                call.request_id,
                operator_id="ops-postgres-race",
                reconciliation_method=GenerationReconciliationMethod.PROVIDER_CONSOLE,
                reconciliation_reference=reference,
            )
        except GenerationBudgetError as error:
            return error

    contenders = [
        asyncio.create_task(reconcile(first, "CONSOLE-POSTGRES-RACE-ONE")),
        asyncio.create_task(reconcile(second, "CONSOLE-POSTGRES-RACE-TWO")),
    ]
    start.set()
    results = await asyncio.gather(*contenders)

    assert sum(isinstance(result, GenerationCall) for result in results) == 1
    assert sum(isinstance(result, GenerationBudgetError) for result in results) == 1
    persisted, period = await _assert_call_and_ledger_consistent(generation_session_factory, call.request_id)
    assert persisted.billing_status == GenerationBillingStatus.RELEASED
    assert persisted.reconciliation_action == GenerationReconciliationAction.CONFIRMED_NO_CHARGE
    assert period.reserved_micro_usd == 0
    assert period.settled_micro_usd == 0


async def test_postgres_reconciliation_ledger_failure_rolls_back_call_update(
    generation_postgres_engine,
    generation_session_factory,
):
    budget, call = await _unknown_call(generation_session_factory, "postgres-reconcile-ledger-rollback")
    async with generation_postgres_engine.begin() as connection:
        await connection.execute(
            text(
                "CREATE FUNCTION fail_generation_reconciliation_ledger_update() RETURNS trigger "
                "LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'test reconciliation ledger failure'; END; $$"
            )
        )
        await connection.execute(
            text(
                "CREATE TRIGGER generation_reconciliation_ledger_update_failure "
                "BEFORE UPDATE ON generation_budget_periods "
                "FOR EACH ROW WHEN (NEW.reserved_micro_usd < OLD.reserved_micro_usd) "
                "EXECUTE FUNCTION fail_generation_reconciliation_ledger_update()"
            )
        )
    try:
        with pytest.raises(DBAPIError):
            await budget.reconcile_unknown_as_no_charge(
                call.request_id,
                operator_id="ops-postgres",
                reconciliation_method=GenerationReconciliationMethod.PROVIDER_CONSOLE,
                reconciliation_reference="CONSOLE-POSTGRES-LEDGER-ROLLBACK",
            )
    finally:
        async with generation_postgres_engine.begin() as connection:
            await connection.execute(
                text("DROP TRIGGER IF EXISTS generation_reconciliation_ledger_update_failure ON generation_budget_periods")
            )
            await connection.execute(text("DROP FUNCTION IF EXISTS fail_generation_reconciliation_ledger_update()"))

    persisted, period = await _assert_call_and_ledger_consistent(generation_session_factory, call.request_id)
    assert persisted.billing_status == GenerationBillingStatus.UNKNOWN
    assert persisted.reconciliation_action is None
    assert period.reserved_micro_usd == 5000
    assert period.settled_micro_usd == 0


async def test_postgres_reconciliation_call_failure_rolls_back_ledger_update(
    generation_postgres_engine,
    generation_session_factory,
):
    budget, call = await _unknown_call(generation_session_factory, "postgres-reconcile-call-rollback")
    async with generation_postgres_engine.begin() as connection:
        await connection.execute(
            text(
                "CREATE FUNCTION fail_generation_reconciliation_call_update() RETURNS trigger "
                "LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'test reconciliation call failure'; END; $$"
            )
        )
        await connection.execute(
            text(
                "CREATE TRIGGER generation_reconciliation_call_update_failure "
                "BEFORE UPDATE ON generation_calls "
                "FOR EACH ROW WHEN (NEW.reconciliation_action IS NOT NULL) "
                "EXECUTE FUNCTION fail_generation_reconciliation_call_update()"
            )
        )
    try:
        with pytest.raises(DBAPIError):
            await budget.reconcile_unknown_as_no_charge(
                call.request_id,
                operator_id="ops-postgres",
                reconciliation_method=GenerationReconciliationMethod.PROVIDER_CONSOLE,
                reconciliation_reference="CONSOLE-POSTGRES-CALL-ROLLBACK",
            )
    finally:
        async with generation_postgres_engine.begin() as connection:
            await connection.execute(
                text("DROP TRIGGER IF EXISTS generation_reconciliation_call_update_failure ON generation_calls")
            )
            await connection.execute(text("DROP FUNCTION IF EXISTS fail_generation_reconciliation_call_update()"))

    persisted, period = await _assert_call_and_ledger_consistent(generation_session_factory, call.request_id)
    assert persisted.billing_status == GenerationBillingStatus.UNKNOWN
    assert persisted.reconciliation_action is None
    assert period.reserved_micro_usd == 5000
    assert period.settled_micro_usd == 0


async def test_postgres_missing_usage_keeps_the_full_reservation_as_unknown(generation_session_factory):
    budget = _service(generation_session_factory)
    call = await budget.reserve_generation_call(_reservation("postgres-missing-usage"), now=TEST_NOW)
    await budget.mark_dispatched(call.request_id, now=TEST_NOW)

    with pytest.raises(GenerationBudgetError) as settlement_error:
        await budget.settle_generation_call(call.request_id, GenerationUsage(prompt_tokens=10), PRICING)

    persisted = await _call(generation_session_factory, call.request_id)
    assert settlement_error.value.code == "generation_usage_incomplete"
    assert persisted.billing_status == GenerationBillingStatus.UNKNOWN
    assert persisted.failure_code == "provider_usage_incomplete"
    assert (await _period(generation_session_factory)).reserved_micro_usd == 5000


async def test_postgres_rejects_duplicate_settle_and_release_operations(generation_session_factory):
    budget = _service(generation_session_factory)
    call = await budget.reserve_generation_call(_reservation("postgres-repeat-settle"), now=TEST_NOW)
    await budget.mark_dispatched(call.request_id, now=TEST_NOW)
    await budget.settle_generation_call(call.request_id, GenerationUsage(prompt_tokens=1, completion_tokens=1), PRICING)

    with pytest.raises(GenerationBudgetError, match="cannot be settled again"):
        await budget.settle_generation_call(call.request_id, GenerationUsage(prompt_tokens=1, completion_tokens=1), PRICING)
    with pytest.raises(GenerationBudgetError, match="cannot release budget"):
        await budget.release_confirmed_no_charge(call.request_id, provider_confirmation="synthetic-confirmation")


async def test_postgres_singapore_month_boundary_creates_separate_budget_periods(generation_session_factory):
    budget = _service(generation_session_factory)

    await budget.reserve_generation_call(
        _reservation("postgres-december"),
        now=datetime(2026, 12, 31, 15, 59, tzinfo=timezone.utc),
    )
    await budget.reserve_generation_call(
        _reservation("postgres-january"),
        now=datetime(2026, 12, 31, 16, 0, tzinfo=timezone.utc),
    )

    december = await _period(generation_session_factory, datetime(2026, 12, 1, tzinfo=timezone.utc).date())
    january = await _period(generation_session_factory, datetime(2027, 1, 1, tzinfo=timezone.utc).date())
    assert december.reserved_micro_usd == 5000
    assert january.reserved_micro_usd == 5000


async def test_postgres_orchestrator_persists_reservation_dispatch_settlement_and_validated_response(
    generation_session_factory,
):
    provider = FakeBudgetedGenerationProvider(_provider_result(_answered_response()))
    flow = _orchestrator(generation_session_factory, provider)

    response = await flow.generate(
        _generation_request(),
        request_id="postgres-orchestrator-success",
    )

    call, period = await _assert_call_and_ledger_consistent(generation_session_factory, "postgres-orchestrator-success")
    assert response.status == "answered"
    assert provider.call_count == 1
    assert call.execution_status == GenerationExecutionStatus.SUCCEEDED
    assert call.billing_status == GenerationBillingStatus.SETTLED
    assert call.actual_micro_usd == 3720
    assert call.provider_request_id == "synthetic-postgres-provider-request"
    assert call.input_citation_ids == ["CIT-TEST-001"]
    assert period.reserved_micro_usd == 0
    assert period.settled_micro_usd == 3720


@pytest.mark.parametrize(
    "raw_content,expected_exception,expected_status",
    [
        ("not valid json", GenerationError, GenerationExecutionStatus.INVALID_RESPONSE),
        (
            _answered_response(citation_id="CIT-NOT-ALLOWED"),
            GenerationValidationError,
            GenerationExecutionStatus.VALIDATION_REJECTED,
        ),
        (
            _answered_response(text="请自行停药。"),
            GenerationValidationError,
            GenerationExecutionStatus.VALIDATION_REJECTED,
        ),
    ],
)
async def test_postgres_orchestrator_settles_known_provider_usage_before_local_rejection(
    generation_session_factory,
    raw_content,
    expected_exception,
    expected_status,
):
    request_id = f"postgres-orchestrator-{expected_status.value}"
    provider = FakeBudgetedGenerationProvider(_provider_result(raw_content))
    flow = _orchestrator(generation_session_factory, provider)

    with pytest.raises(expected_exception):
        await flow.generate(_generation_request(), request_id=request_id)

    call, period = await _assert_call_and_ledger_consistent(generation_session_factory, request_id)
    assert provider.call_count == 1
    assert call.execution_status == expected_status
    assert call.billing_status == GenerationBillingStatus.SETTLED
    assert call.actual_micro_usd == 3720
    assert period.settled_micro_usd == 3720


async def test_postgres_orchestrator_timeout_and_missing_usage_persist_unknown_billing(generation_session_factory):
    timeout_provider = FakeBudgetedGenerationProvider(GenerationProviderTimeout())
    timeout_flow = _orchestrator(generation_session_factory, timeout_provider)
    with pytest.raises(BudgetedGenerationError) as timeout_error:
        await timeout_flow.generate(_generation_request(), request_id="postgres-orchestrator-timeout")
    timeout_call, _ = await _assert_call_and_ledger_consistent(generation_session_factory, "postgres-orchestrator-timeout")
    assert timeout_error.value.code == "generation_provider_timeout"
    assert timeout_provider.call_count == 1
    assert timeout_call.execution_status == GenerationExecutionStatus.TIMEOUT
    assert timeout_call.billing_status == GenerationBillingStatus.UNKNOWN
    assert timeout_call.failure_code == "provider_timeout"

    missing_usage_provider = FakeBudgetedGenerationProvider(_provider_result(_answered_response(), usage=None))
    missing_usage_flow = _orchestrator(generation_session_factory, missing_usage_provider)
    with pytest.raises(BudgetedGenerationError) as usage_error:
        await missing_usage_flow.generate(
            _generation_request(),
            request_id="postgres-orchestrator-missing-usage",
        )
    usage_call, _ = await _assert_call_and_ledger_consistent(generation_session_factory, "postgres-orchestrator-missing-usage")
    assert usage_error.value.code == "generation_usage_incomplete"
    assert missing_usage_provider.call_count == 1
    assert usage_call.execution_status == GenerationExecutionStatus.SUCCEEDED
    assert usage_call.billing_status == GenerationBillingStatus.UNKNOWN
    assert usage_call.failure_code == "provider_usage_missing"


async def test_postgres_orchestrator_budget_denial_and_duplicate_request_id_never_repeat_provider_call(
    generation_session_factory,
):
    denied_provider = FakeBudgetedGenerationProvider(_provider_result(_answered_response()))
    denied_flow = _orchestrator(generation_session_factory, denied_provider, monthly_budget=Decimal("0.003"))
    with pytest.raises(BudgetedGenerationError) as denied_error:
        await denied_flow.generate(_generation_request(), request_id="postgres-orchestrator-denied")
    assert denied_error.value.code == "generation_budget_exceeded"
    assert denied_provider.call_count == 0
    assert await _call_count(generation_session_factory) == 0

    provider = FakeBudgetedGenerationProvider(_provider_result(_answered_response()))
    flow = _orchestrator(generation_session_factory, provider)
    await flow.generate(_generation_request(), request_id="postgres-orchestrator-idempotent")
    with pytest.raises(BudgetedGenerationError) as duplicate_error:
        await flow.generate(_generation_request(), request_id="postgres-orchestrator-idempotent")
    assert duplicate_error.value.code == "generation_request_already_reserved"
    assert provider.call_count == 1


async def test_postgres_orchestrator_settlement_transaction_failure_holds_recoverable_reservation(
    generation_postgres_engine,
    generation_session_factory,
):
    provider = FakeBudgetedGenerationProvider(_provider_result(_answered_response()))
    flow = _orchestrator(generation_session_factory, provider)
    async with generation_postgres_engine.begin() as connection:
        await connection.execute(
            text(
                "CREATE FUNCTION fail_generation_settlement_update() RETURNS trigger "
                "LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'test settlement update failure'; END; $$"
            )
        )
        await connection.execute(
            text(
                "CREATE TRIGGER generation_settlement_update_failure "
                "BEFORE UPDATE ON generation_budget_periods "
                "FOR EACH ROW WHEN (NEW.settled_micro_usd > OLD.settled_micro_usd) "
                "EXECUTE FUNCTION fail_generation_settlement_update()"
            )
        )
    try:
        with pytest.raises(BudgetedGenerationError) as settlement_error:
            await flow.generate(
                _generation_request(),
                request_id="postgres-orchestrator-settlement-failure",
            )
    finally:
        async with generation_postgres_engine.begin() as connection:
            await connection.execute(text("DROP TRIGGER IF EXISTS generation_settlement_update_failure ON generation_budget_periods"))
            await connection.execute(text("DROP FUNCTION IF EXISTS fail_generation_settlement_update()"))

    call = await _call(generation_session_factory, "postgres-orchestrator-settlement-failure")
    period = await _period_for_call(generation_session_factory, call)
    assert settlement_error.value.code == "generation_settlement_failed"
    assert provider.call_count == 1
    assert call.execution_status == GenerationExecutionStatus.DISPATCHED
    assert call.billing_status == GenerationBillingStatus.RESERVED
    assert call.actual_micro_usd is None
    assert period.reserved_micro_usd == 3720
    assert period.settled_micro_usd == 0
