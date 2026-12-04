"""Add auditable manual reconciliation for unknown generation billing.

Revision ID: 0012_generation_reconciliation
Revises: 0011_generation_budget_audit
Create Date: 2026-12-01
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0012_generation_reconciliation"
down_revision = "0011_generation_budget_audit"
branch_labels = None
depends_on = None


generation_reconciliation_action = postgresql.ENUM(
    "confirmed_no_charge",
    "confirmed_charge",
    name="generation_reconciliation_action",
    create_type=False,
)
generation_reconciliation_method = postgresql.ENUM(
    "provider_console",
    "provider_invoice",
    "provider_support_confirmation",
    name="generation_reconciliation_method",
    create_type=False,
)


def upgrade() -> None:
    bind = op.get_bind()
    postgresql.ENUM(*generation_reconciliation_action.enums, name=generation_reconciliation_action.name).create(
        bind, checkfirst=True
    )
    postgresql.ENUM(*generation_reconciliation_method.enums, name=generation_reconciliation_method.name).create(
        bind, checkfirst=True
    )
    op.add_column(
        "generation_calls",
        sa.Column("reconciliation_action", generation_reconciliation_action, nullable=True),
    )
    op.add_column(
        "generation_calls",
        sa.Column("reconciliation_method", generation_reconciliation_method, nullable=True),
    )
    op.add_column("generation_calls", sa.Column("reconciliation_reference", sa.String(length=200), nullable=True))
    op.add_column("generation_calls", sa.Column("reconciled_by", sa.String(length=100), nullable=True))
    op.add_column("generation_calls", sa.Column("reconciled_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "ck_generation_call_reconciliation_state",
        "generation_calls",
        "(reconciliation_action IS NULL AND reconciliation_method IS NULL "
        "AND reconciliation_reference IS NULL AND reconciled_by IS NULL AND reconciled_at IS NULL) "
        "OR (reconciliation_action = 'confirmed_no_charge' AND billing_status = 'released' "
        "AND reconciliation_method IS NOT NULL AND reconciliation_reference IS NOT NULL "
        "AND btrim(reconciliation_reference) <> '' AND reconciled_by IS NOT NULL "
        "AND btrim(reconciled_by) <> '' AND reconciled_at IS NOT NULL) "
        "OR (reconciliation_action = 'confirmed_charge' AND billing_status = 'settled' "
        "AND reconciliation_method IS NOT NULL AND reconciliation_reference IS NOT NULL "
        "AND btrim(reconciliation_reference) <> '' AND reconciled_by IS NOT NULL "
        "AND btrim(reconciled_by) <> '' AND reconciled_at IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_generation_call_reconciliation_state", "generation_calls", type_="check")
    op.drop_column("generation_calls", "reconciled_at")
    op.drop_column("generation_calls", "reconciled_by")
    op.drop_column("generation_calls", "reconciliation_reference")
    op.drop_column("generation_calls", "reconciliation_method")
    op.drop_column("generation_calls", "reconciliation_action")
    bind = op.get_bind()
    postgresql.ENUM(*generation_reconciliation_method.enums, name=generation_reconciliation_method.name).drop(
        bind, checkfirst=True
    )
    postgresql.ENUM(*generation_reconciliation_action.enums, name=generation_reconciliation_action.name).drop(
        bind, checkfirst=True
    )
