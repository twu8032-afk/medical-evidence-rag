import importlib.util
from pathlib import Path

from sqlalchemy import BigInteger, CheckConstraint, Date, Enum, ForeignKeyConstraint, UniqueConstraint

from app.db.models import (
    Base,
    GenerationBillingStatus,
    GenerationBudgetPeriod,
    GenerationCall,
    GenerationExecutionStatus,
    GenerationReconciliationAction,
    GenerationReconciliationMethod,
)


def _constraint_names(table, constraint_type: type[object]) -> set[str]:
    return {constraint.name for constraint in table.constraints if isinstance(constraint, constraint_type)}


def _check_sql(table) -> set[str]:
    return {str(constraint.sqltext) for constraint in table.constraints if isinstance(constraint, CheckConstraint)}


def test_generation_budget_and_audit_models_are_registered_with_expected_columns():
    assert GenerationBudgetPeriod.__tablename__ in Base.metadata.tables
    assert GenerationCall.__tablename__ in Base.metadata.tables

    budget = Base.metadata.tables["generation_budget_periods"]
    calls = Base.metadata.tables["generation_calls"]

    assert set(budget.primary_key.columns.keys()) == {"id"}
    assert set(calls.primary_key.columns.keys()) == {"id"}
    assert isinstance(budget.c.period_start.type, Date)
    assert all(
        isinstance(budget.c[column_name].type, BigInteger)
        for column_name in ("budget_limit_micro_usd", "settled_micro_usd", "reserved_micro_usd")
    )
    assert all(
        isinstance(calls.c[column_name].type, BigInteger)
        for column_name in (
            "reserved_micro_usd",
            "actual_micro_usd",
            "input_tokens",
            "cached_input_tokens",
            "output_tokens",
            "reasoning_tokens",
        )
    )


def test_generation_budget_and_audit_metadata_has_unique_foreign_key_and_nonnegative_constraints():
    budget = Base.metadata.tables["generation_budget_periods"]
    calls = Base.metadata.tables["generation_calls"]

    assert "period_start" in {
        column.name for constraint in budget.constraints if isinstance(constraint, UniqueConstraint) for column in constraint.columns
    }
    assert "request_id" in {
        column.name for constraint in calls.constraints if isinstance(constraint, UniqueConstraint) for column in constraint.columns
    }
    foreign_keys = [constraint for constraint in calls.constraints if isinstance(constraint, ForeignKeyConstraint)]
    assert len(foreign_keys) == 1
    assert [element.target_fullname for element in foreign_keys[0].elements] == ["generation_budget_periods.id"]
    assert foreign_keys[0].elements[0].ondelete == "RESTRICT"

    assert {
        "ck_generation_budget_period_limit_nonnegative",
        "ck_generation_budget_period_settled_nonnegative",
        "ck_generation_budget_period_reserved_nonnegative",
    }.issubset(_constraint_names(budget, CheckConstraint))
    assert {
        "ck_generation_call_reserved_nonnegative",
        "ck_generation_call_actual_nonnegative",
        "ck_generation_call_input_tokens_nonnegative",
        "ck_generation_call_cached_input_tokens_nonnegative",
        "ck_generation_call_output_tokens_nonnegative",
        "ck_generation_call_reasoning_tokens_nonnegative",
    }.issubset(_constraint_names(calls, CheckConstraint))
    assert "actual_micro_usd IS NULL OR actual_micro_usd >= 0" in _check_sql(calls)


def test_generation_lifecycle_statuses_are_separate_and_explicit():
    calls = Base.metadata.tables["generation_calls"]

    execution_type = calls.c.execution_status.type
    billing_type = calls.c.billing_status.type
    assert isinstance(execution_type, Enum)
    assert isinstance(billing_type, Enum)
    assert execution_type.enums == [status.value for status in GenerationExecutionStatus]
    assert billing_type.enums == [status.value for status in GenerationBillingStatus]
    assert GenerationExecutionStatus.VALIDATION_REJECTED.value in execution_type.enums
    assert GenerationBillingStatus.UNKNOWN.value in billing_type.enums
    assert calls.c.execution_status.name != calls.c.billing_status.name


def test_generation_reconciliation_audit_metadata_is_explicit_and_bounded():
    calls = Base.metadata.tables["generation_calls"]

    action_type = calls.c.reconciliation_action.type
    method_type = calls.c.reconciliation_method.type
    assert isinstance(action_type, Enum)
    assert isinstance(method_type, Enum)
    assert action_type.enums == [action.value for action in GenerationReconciliationAction]
    assert method_type.enums == [method.value for method in GenerationReconciliationMethod]
    assert calls.c.reconciliation_reference.type.length == 200
    assert calls.c.reconciled_by.type.length == 100
    assert calls.c.reconciliation_action.nullable
    assert calls.c.reconciliation_method.nullable
    assert calls.c.reconciliation_reference.nullable
    assert calls.c.reconciled_by.nullable
    assert calls.c.reconciled_at.nullable


def test_generation_audit_metadata_excludes_prompt_evidence_completion_and_api_key_fields():
    prohibited = {"question", "prompt", "evidence", "completion", "api_key"}
    assert prohibited.isdisjoint(Base.metadata.tables["generation_calls"].columns.keys())


def test_generation_budget_audit_migration_follows_current_head_without_running_it():
    path = Path(__file__).resolve().parents[1] / "app" / "db" / "migrations" / "versions" / "0011_create_generation_budget_and_audit.py"
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    assert migration.revision == "0011_generation_budget_audit"
    assert migration.down_revision == "0010_eval_dataset_governance"


def test_generation_reconciliation_migration_follows_generation_budget_migration_without_running_it():
    path = (
        Path(__file__).resolve().parents[1]
        / "app"
        / "db"
        / "migrations"
        / "versions"
        / "0012_add_generation_unknown_billing_reconciliation.py"
    )
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    assert migration.revision == "0012_generation_reconciliation"
    assert migration.down_revision == "0011_generation_budget_audit"
    assert migration.generation_reconciliation_action.enums == [
        action.value for action in GenerationReconciliationAction
    ]
    assert migration.generation_reconciliation_method.enums == [
        method.value for method in GenerationReconciliationMethod
    ]
