"""Create traceable sections and immutable evidence chunks.

Revision ID: 0003_create_traceable_content
Revises: 0002_create_document_catalog
Create Date: 2026-09-19
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0003_create_traceable_content"
down_revision = "0002_create_document_catalog"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sections",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("document_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("parent_section_id", postgresql.UUID(as_uuid=True)),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("heading", sa.String(length=500), nullable=False),
        sa.Column("section_path", postgresql.ARRAY(sa.String(length=500)), nullable=False),
        sa.Column("page_start", sa.Integer()),
        sa.Column("page_end", sa.Integer()),
        sa.Column("content_type", sa.String(length=20), nullable=False, server_default="text"),
        sa.Column("text", sa.Text(), nullable=False),
        sa.CheckConstraint("page_start IS NULL OR page_start > 0", name="ck_section_page_start"),
        sa.CheckConstraint("page_end IS NULL OR page_start IS NULL OR page_end >= page_start", name="ck_section_page_range"),
        sa.ForeignKeyConstraint(["document_version_id"], ["document_versions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["parent_section_id"], ["sections.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("document_version_id", "id", name="uq_section_version_id"),
        sa.UniqueConstraint("document_version_id", "ordinal", name="uq_section_version_ordinal"),
    )
    op.create_table(
        "chunks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("citation_id", sa.String(length=160), nullable=False),
        sa.Column("document_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("section_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("char_start", sa.Integer()),
        sa.Column("char_end", sa.Integer()),
        sa.Column("page_start", sa.Integer()),
        sa.Column("page_end", sa.Integer()),
        sa.Column("source_locator", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.CheckConstraint("token_count > 0", name="ck_chunk_token_count"),
        sa.CheckConstraint("char_start IS NULL OR char_start >= 0", name="ck_chunk_char_start"),
        sa.CheckConstraint("char_end IS NULL OR char_start IS NULL OR char_end > char_start", name="ck_chunk_char_range"),
        sa.CheckConstraint("page_start IS NULL OR page_start > 0", name="ck_chunk_page_start"),
        sa.CheckConstraint("page_end IS NULL OR page_start IS NULL OR page_end >= page_start", name="ck_chunk_page_range"),
        sa.ForeignKeyConstraint(["document_version_id"], ["document_versions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["document_version_id", "section_id"],
            ["sections.document_version_id", "sections.id"],
            name="fk_chunk_section_same_version",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("citation_id", name="uq_chunk_citation_id"),
        sa.UniqueConstraint("document_version_id", "ordinal", name="uq_chunk_version_ordinal"),
    )
    op.execute(
        """
        CREATE FUNCTION prevent_chunk_mutation() RETURNS trigger AS $$
        BEGIN
          RAISE EXCEPTION 'evidence chunks are immutable; publish a new document or index version instead';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER chunk_immutable
          BEFORE UPDATE OR DELETE ON chunks
          FOR EACH ROW EXECUTE FUNCTION prevent_chunk_mutation()
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION prevent_chunk_mutation()")
    op.drop_table("chunks")
    op.drop_table("sections")
