"""Create ingestion jobs and index version tracking.

Revision ID: 0004_ingestion_index
Revises: 0003_create_traceable_content
Create Date: 2026-09-19
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0004_ingestion_index"
down_revision = "0003_create_traceable_content"
branch_labels = None
depends_on = None

index_status = postgresql.ENUM("building", "published", "failed", name="index_status", create_type=False)
ingestion_status = postgresql.ENUM("pending", "running", "succeeded", "failed", name="ingestion_status", create_type=False)


def upgrade() -> None:
    postgresql.ENUM(*index_status.enums, name=index_status.name).create(op.get_bind(), checkfirst=True)
    postgresql.ENUM(*ingestion_status.enums, name=ingestion_status.name).create(op.get_bind(), checkfirst=True)
    op.create_table(
        "index_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("label", sa.String(length=100), nullable=False, unique=True),
        sa.Column("status", index_status, nullable=False, server_default="building"),
        sa.Column("chunking_config", postgresql.JSONB(), nullable=False),
        sa.Column("embedding_config", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "ingestion_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("document_version_id", postgresql.UUID(as_uuid=True)),
        sa.Column("index_version_id", postgresql.UUID(as_uuid=True)),
        sa.Column("status", ingestion_status, nullable=False, server_default="pending"),
        sa.Column("input_manifest", postgresql.JSONB(), nullable=False),
        sa.Column("error_code", sa.String(length=100)),
        sa.Column("error_detail", sa.Text()),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["document_version_id"], ["document_versions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["index_version_id"], ["index_versions.id"], ondelete="RESTRICT"),
    )


def downgrade() -> None:
    op.drop_table("ingestion_jobs")
    op.drop_table("index_versions")
    postgresql.ENUM(*ingestion_status.enums, name=ingestion_status.name).drop(op.get_bind(), checkfirst=True)
    postgresql.ENUM(*index_status.enums, name=index_status.name).drop(op.get_bind(), checkfirst=True)
