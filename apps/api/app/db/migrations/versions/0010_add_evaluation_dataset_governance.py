"""Persist evaluation dataset governance metadata.

Revision ID: 0010_eval_dataset_governance
Revises: 0009_clinical_trial_registration
Create Date: 2026-09-20
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0010_eval_dataset_governance"
down_revision = "0009_clinical_trial_registration"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("evaluation_cases", sa.Column("annotator_id", sa.String(length=100)))
    op.add_column("evaluation_cases", sa.Column("reviewer_id", sa.String(length=100)))
    op.add_column("evaluation_cases", sa.Column("reviewed_on", sa.Date()))
    op.add_column("evaluation_cases", sa.Column("review_status", sa.String(length=30)))
    op.add_column(
        "evaluation_runs",
        sa.Column("dataset_governance", postgresql.JSONB(), server_default="{}", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("evaluation_runs", "dataset_governance")
    op.drop_column("evaluation_cases", "review_status")
    op.drop_column("evaluation_cases", "reviewed_on")
    op.drop_column("evaluation_cases", "reviewer_id")
    op.drop_column("evaluation_cases", "annotator_id")
