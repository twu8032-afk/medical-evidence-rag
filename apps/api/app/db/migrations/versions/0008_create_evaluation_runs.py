"""Create reproducible evaluation run records.

Revision ID: 0008_evaluation_runs
Revises: 0007_vector_snapshot_membership
Create Date: 2026-09-20
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0008_evaluation_runs"
down_revision = "0007_vector_snapshot_membership"
branch_labels = None
depends_on = None


answer_status = postgresql.ENUM(
    "answered", "insufficient_evidence", "conflicting_sources", "out_of_scope", name="answer_status", create_type=False
)


def upgrade() -> None:
    op.add_column("evaluation_cases", sa.Column("dataset_name", sa.String(length=100), server_default="legacy", nullable=False))
    op.add_column("evaluation_cases", sa.Column("dataset_version", sa.String(length=100), server_default="legacy", nullable=False))
    op.add_column("evaluation_cases", sa.Column("dataset_scope", sa.String(length=100), server_default="unclassified", nullable=False))
    op.add_column("evaluation_cases", sa.Column("category", sa.String(length=100), server_default="unclassified", nullable=False))
    op.add_column("evaluation_cases", sa.Column("relevance_grades", postgresql.JSONB(), server_default="{}", nullable=False))
    op.add_column("evaluation_cases", sa.Column("filters", postgresql.JSONB(), server_default="{}", nullable=False))
    op.drop_constraint("evaluation_cases_question_key", "evaluation_cases", type_="unique")
    op.create_unique_constraint(
        "uq_evaluation_case_dataset_question",
        "evaluation_cases",
        ["dataset_name", "dataset_version", "question"],
    )
    op.create_table(
        "evaluation_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("dataset_name", sa.String(length=100), nullable=False),
        sa.Column("dataset_version", sa.String(length=100), nullable=False),
        sa.Column("dataset_scope", sa.String(length=100), nullable=False),
        sa.Column("strategy", sa.String(length=100), nullable=False),
        sa.Column("index_version_id", postgresql.UUID(as_uuid=True)),
        sa.Column("retrieval_config", postgresql.JSONB(), nullable=False),
        sa.Column("model_config", postgresql.JSONB(), nullable=False),
        sa.Column("code_revision", sa.String(length=100)),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("case_count", sa.Integer(), nullable=False),
        sa.Column("summary_metrics", postgresql.JSONB()),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["index_version_id"], ["index_versions.id"], ondelete="RESTRICT"),
    )
    op.create_table(
        "evaluation_case_results",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("evaluation_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("evaluation_case_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("expected_status", answer_status, nullable=False),
        sa.Column("actual_status", answer_status),
        sa.Column("returned_citation_ids", postgresql.ARRAY(sa.String(length=160)), nullable=False),
        sa.Column("latency_ms", sa.Integer()),
        sa.Column("cost_microunits", sa.Integer()),
        sa.Column("metrics", postgresql.JSONB(), nullable=False),
        sa.Column("failure_reason", sa.Text()),
        sa.ForeignKeyConstraint(["evaluation_run_id"], ["evaluation_runs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["evaluation_case_id"], ["evaluation_cases.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("evaluation_run_id", "evaluation_case_id", name="uq_evaluation_run_case"),
    )


def downgrade() -> None:
    op.drop_table("evaluation_case_results")
    op.drop_table("evaluation_runs")
    op.drop_constraint("uq_evaluation_case_dataset_question", "evaluation_cases", type_="unique")
    op.create_unique_constraint("evaluation_cases_question_key", "evaluation_cases", ["question"])
    op.drop_column("evaluation_cases", "filters")
    op.drop_column("evaluation_cases", "relevance_grades")
    op.drop_column("evaluation_cases", "category")
    op.drop_column("evaluation_cases", "dataset_scope")
    op.drop_column("evaluation_cases", "dataset_version")
    op.drop_column("evaluation_cases", "dataset_name")
