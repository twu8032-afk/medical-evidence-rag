"""Create generation budget and audit records.

Revision ID: 0011_generation_budget_audit
Revises: 0010_eval_dataset_governance
Create Date: 2026-12-01
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0011_generation_budget_audit"
down_revision = "0010_eval_dataset_governance"
branch_labels = None
depends_on = None


generation_execution_status = postgresql.ENUM(
    "reserved",
    "dispatched",
    "succeeded",
    "provider_failed",
    "timeout",
    "invalid_response",
    "validation_rejected",
    name="generation_execution_status",
    create_type=False,
)
generation_billing_status = postgresql.ENUM(
    "reserved",
    "settled",
    "released",
    "unknown",
    "settlement_failed",
    name="generation_billing_status",
    create_type=False,
)


def upgrade() -> None:
    bind = op.get_bind()
    postgresql.ENUM(*generation_execution_status.enums, name=generation_execution_status.name).create(bind, checkfirst=True)
    postgresql.ENUM(*generation_billing_status.enums, name=generation_billing_status.name).create(bind, checkfirst=True)
    op.create_table(
        "generation_budget_periods",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("period_start", sa.Date(), nullable=False, unique=True),
        sa.Column("timezone", sa.String(length=100), nullable=False, server_default="Asia/Singapore"),
        sa.Column("budget_limit_micro_usd", sa.BigInteger(), nullable=False),
        sa.Column("settled_micro_usd", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("reserved_micro_usd", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("budget_limit_micro_usd >= 0", name="ck_generation_budget_period_limit_nonnegative"),
        sa.CheckConstraint("settled_micro_usd >= 0", name="ck_generation_budget_period_settled_nonnegative"),
        sa.CheckConstraint("reserved_micro_usd >= 0", name="ck_generation_budget_period_reserved_nonnegative"),
    )
    op.create_table(
        "generation_calls",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("request_id", sa.String(length=100), nullable=False, unique=True),
        sa.Column("budget_period_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider", sa.String(length=100), nullable=False),
        sa.Column("model", sa.String(length=200), nullable=False),
        sa.Column("prompt_version", sa.String(length=100), nullable=False),
        sa.Column("reserved_micro_usd", sa.BigInteger(), nullable=False),
        sa.Column("actual_micro_usd", sa.BigInteger()),
        sa.Column("input_tokens", sa.BigInteger()),
        sa.Column("cached_input_tokens", sa.BigInteger()),
        sa.Column("output_tokens", sa.BigInteger()),
        sa.Column("reasoning_tokens", sa.BigInteger()),
        sa.Column("provider_request_id", sa.String(length=200)),
        sa.Column("execution_status", generation_execution_status, nullable=False),
        sa.Column("billing_status", generation_billing_status, nullable=False),
        sa.Column("input_citation_ids", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("claim_citation_map", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("output_sha256", sa.String(length=64)),
        sa.Column("failure_code", sa.String(length=100)),
        sa.Column("pricing_snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("latency_ms", sa.Integer()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("dispatched_at", sa.DateTime(timezone=True)),
        sa.Column("settled_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("reserved_micro_usd >= 0", name="ck_generation_call_reserved_nonnegative"),
        sa.CheckConstraint("actual_micro_usd IS NULL OR actual_micro_usd >= 0", name="ck_generation_call_actual_nonnegative"),
        sa.CheckConstraint("input_tokens IS NULL OR input_tokens >= 0", name="ck_generation_call_input_tokens_nonnegative"),
        sa.CheckConstraint(
            "cached_input_tokens IS NULL OR cached_input_tokens >= 0",
            name="ck_generation_call_cached_input_tokens_nonnegative",
        ),
        sa.CheckConstraint("output_tokens IS NULL OR output_tokens >= 0", name="ck_generation_call_output_tokens_nonnegative"),
        sa.CheckConstraint(
            "reasoning_tokens IS NULL OR reasoning_tokens >= 0",
            name="ck_generation_call_reasoning_tokens_nonnegative",
        ),
        sa.CheckConstraint("latency_ms IS NULL OR latency_ms >= 0", name="ck_generation_call_latency_nonnegative"),
        sa.ForeignKeyConstraint(["budget_period_id"], ["generation_budget_periods.id"], ondelete="RESTRICT"),
    )
    op.create_index("ix_generation_calls_budget_period_id", "generation_calls", ["budget_period_id"])


def downgrade() -> None:
    op.drop_index("ix_generation_calls_budget_period_id", table_name="generation_calls")
    op.drop_table("generation_calls")
    op.drop_table("generation_budget_periods")
    bind = op.get_bind()
    postgresql.ENUM(*generation_billing_status.enums, name=generation_billing_status.name).drop(bind, checkfirst=True)
    postgresql.ENUM(*generation_execution_status.enums, name=generation_execution_status.name).drop(bind, checkfirst=True)
