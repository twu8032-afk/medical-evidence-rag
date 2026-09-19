"""Create evaluation cases and query audit records.

Revision ID: 0005_evaluation_audit
Revises: 0004_ingestion_index
Create Date: 2026-09-19
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0005_evaluation_audit"
down_revision = "0004_ingestion_index"
branch_labels = None
depends_on = None

answer_status = postgresql.ENUM(
    "answered", "insufficient_evidence", "conflicting_sources", "out_of_scope", name="answer_status", create_type=False
)
query_answer_status = postgresql.ENUM(
    "answered", "insufficient_evidence", "conflicting_sources", "out_of_scope", name="query_answer_status", create_type=False
)


def upgrade() -> None:
    postgresql.ENUM(*answer_status.enums, name=answer_status.name).create(op.get_bind(), checkfirst=True)
    postgresql.ENUM(*query_answer_status.enums, name=query_answer_status.name).create(op.get_bind(), checkfirst=True)
    op.create_table(
        "evaluation_cases",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("question", sa.Text(), nullable=False, unique=True),
        sa.Column("expected_status", answer_status, nullable=False),
        sa.Column("expected_answer", sa.Text()),
        sa.Column("acceptable_citation_ids", postgresql.ARRAY(sa.String(length=160)), nullable=False),
        sa.Column("annotation_version", sa.String(length=100), nullable=False),
        sa.Column("notes", sa.Text()),
    )
    op.create_table(
        "query_audits",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("request_id", sa.String(length=100), nullable=False, unique=True),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("answer_status", query_answer_status, nullable=False),
        sa.Column("index_version_id", postgresql.UUID(as_uuid=True)),
        sa.Column("retrieval_config", postgresql.JSONB(), nullable=False),
        sa.Column("model_config", postgresql.JSONB(), nullable=False),
        sa.Column("latency_ms", sa.Integer()),
        sa.Column("cost_microunits", sa.Integer()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["index_version_id"], ["index_versions.id"], ondelete="RESTRICT"),
    )


def downgrade() -> None:
    op.drop_table("query_audits")
    op.drop_table("evaluation_cases")
    postgresql.ENUM(*query_answer_status.enums, name=query_answer_status.name).drop(op.get_bind(), checkfirst=True)
    postgresql.ENUM(*answer_status.enums, name=answer_status.name).drop(op.get_bind(), checkfirst=True)
