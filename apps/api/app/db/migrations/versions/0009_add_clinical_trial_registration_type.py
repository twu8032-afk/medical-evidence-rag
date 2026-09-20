"""Add the clinical trial registration document type.

Revision ID: 0009_clinical_trial_registration
Revises: 0008_evaluation_runs
Create Date: 2026-09-20
"""

from alembic import op


revision = "0009_clinical_trial_registration"
down_revision = "0008_evaluation_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TYPE document_type ADD VALUE IF NOT EXISTS 'clinical_trial_registration'")


def downgrade() -> None:
    # PostgreSQL enum values cannot be safely removed without rebuilding dependent columns.
    pass
