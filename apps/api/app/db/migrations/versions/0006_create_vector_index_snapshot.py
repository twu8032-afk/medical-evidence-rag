"""Create immutable vector index snapshots.

Revision ID: 0006_vector_index_snapshot
Revises: 0005_evaluation_audit
Create Date: 2026-09-19
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0006_vector_index_snapshot"
down_revision = "0005_evaluation_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("index_versions", sa.Column("document_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("index_versions", sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("index_versions", sa.Column("embedded_chunk_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("index_versions", sa.Column("total_latency_ms", sa.Integer()))
    op.add_column("index_versions", sa.Column("total_prompt_tokens", sa.Integer()))
    op.add_column("index_versions", sa.Column("cost_microunits", sa.Integer()))
    op.add_column("index_versions", sa.Column("error_code", sa.String(length=100)))
    op.add_column("index_versions", sa.Column("error_detail", sa.Text()))
    op.create_table(
        "index_document_versions",
        sa.Column("index_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["index_version_id"], ["index_versions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["document_version_id"], ["document_versions.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("index_version_id", "document_version_id", name="pk_index_document_versions"),
    )
    op.execute(
        """
        CREATE TABLE chunk_embeddings (
          id uuid PRIMARY KEY,
          index_version_id uuid NOT NULL REFERENCES index_versions(id) ON DELETE RESTRICT,
          chunk_id uuid NOT NULL REFERENCES chunks(id) ON DELETE RESTRICT,
          embedding vector(4096) NOT NULL,
          input_sha256 varchar(64) NOT NULL,
          provider_request_id varchar(200),
          latency_ms integer,
          prompt_tokens integer,
          created_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT uq_chunk_embedding_index_chunk UNIQUE (index_version_id, chunk_id)
        )
        """
    )
    op.create_index("ix_chunk_embeddings_index_version", "chunk_embeddings", ["index_version_id"])
    op.execute(
        """
        CREATE FUNCTION prevent_published_index_mutation() RETURNS trigger AS $$
        BEGIN
          IF OLD.status = 'published' THEN
            RAISE EXCEPTION 'published index versions are immutable; create a new index version instead';
          END IF;
          IF TG_OP = 'DELETE' THEN
            RETURN OLD;
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER index_version_published_immutable
          BEFORE UPDATE OR DELETE ON index_versions
          FOR EACH ROW EXECUTE FUNCTION prevent_published_index_mutation()
        """
    )
    op.execute(
        """
        CREATE FUNCTION prevent_index_snapshot_member_mutation() RETURNS trigger AS $$
        BEGIN
          RAISE EXCEPTION 'index snapshot members are immutable';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER index_document_versions_immutable
          BEFORE UPDATE OR DELETE ON index_document_versions
          FOR EACH ROW EXECUTE FUNCTION prevent_index_snapshot_member_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER chunk_embeddings_immutable
          BEFORE UPDATE OR DELETE ON chunk_embeddings
          FOR EACH ROW EXECUTE FUNCTION prevent_index_snapshot_member_mutation()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER index_version_published_immutable ON index_versions")
    op.drop_table("chunk_embeddings")
    op.drop_table("index_document_versions")
    op.execute("DROP FUNCTION prevent_index_snapshot_member_mutation()")
    op.execute("DROP FUNCTION prevent_published_index_mutation()")
    op.drop_column("index_versions", "error_detail")
    op.drop_column("index_versions", "error_code")
    op.drop_column("index_versions", "cost_microunits")
    op.drop_column("index_versions", "total_prompt_tokens")
    op.drop_column("index_versions", "total_latency_ms")
    op.drop_column("index_versions", "embedded_chunk_count")
    op.drop_column("index_versions", "chunk_count")
    op.drop_column("index_versions", "document_count")
