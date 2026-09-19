"""Create source documents and immutable document versions.

Revision ID: 0002_create_document_catalog
Revises: 0001_enable_pgvector
Create Date: 2026-09-19
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0002_create_document_catalog"
down_revision = "0001_enable_pgvector"
branch_labels = None
depends_on = None

document_type = postgresql.ENUM(
    "drug_label", "clinical_guideline", "regulatory_notice", name="document_type", create_type=False
)
document_version_status = postgresql.ENUM(
    "registered", "validated", "parsed", "indexing", "published", "failed", name="document_version_status", create_type=False
)


def upgrade() -> None:
    postgresql.ENUM(*document_type.enums, name=document_type.name).create(op.get_bind(), checkfirst=True)
    postgresql.ENUM(*document_version_status.enums, name=document_version_status.name).create(op.get_bind(), checkfirst=True)

    op.create_table(
        "source_documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("organization", sa.String(length=300), nullable=False),
        sa.Column("document_type", document_type, nullable=False),
        sa.Column("source_url", sa.String(length=2000), nullable=False),
        sa.Column("license_notice", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_table(
        "document_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("source_document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_label", sa.String(length=100), nullable=False),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("publication_date", sa.Date()),
        sa.Column("language", sa.String(length=20), nullable=False, server_default="zh-CN"),
        sa.Column("file_sha256", sa.String(length=64), nullable=False),
        sa.Column("source_file_uri", sa.String(length=2000), nullable=False),
        sa.Column("parser_version", sa.String(length=100), nullable=False),
        sa.Column("status", document_version_status, nullable=False, server_default="registered"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("file_sha256 ~ '^[0-9a-f]{64}$'", name="ck_document_version_sha256"),
        sa.ForeignKeyConstraint(["source_document_id"], ["source_documents.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("source_document_id", "file_sha256", name="uq_document_version_source_hash"),
        sa.UniqueConstraint("source_document_id", "version_label", "effective_date", name="uq_document_version_identity"),
    )
    op.execute(
        """
        CREATE FUNCTION prevent_document_version_identity_change() RETURNS trigger AS $$
        BEGIN
          IF OLD.source_document_id IS DISTINCT FROM NEW.source_document_id
             OR OLD.version_label IS DISTINCT FROM NEW.version_label
             OR OLD.effective_date IS DISTINCT FROM NEW.effective_date
             OR OLD.publication_date IS DISTINCT FROM NEW.publication_date
             OR OLD.language IS DISTINCT FROM NEW.language
             OR OLD.file_sha256 IS DISTINCT FROM NEW.file_sha256
             OR OLD.source_file_uri IS DISTINCT FROM NEW.source_file_uri
             OR OLD.parser_version IS DISTINCT FROM NEW.parser_version THEN
            RAISE EXCEPTION 'document version identity is immutable; create a new version instead';
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER document_version_identity_immutable
          BEFORE UPDATE ON document_versions
          FOR EACH ROW EXECUTE FUNCTION prevent_document_version_identity_change()
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION prevent_document_version_identity_change()")
    op.drop_table("document_versions")
    op.drop_table("source_documents")
    postgresql.ENUM(*document_version_status.enums, name=document_version_status.name).drop(op.get_bind(), checkfirst=True)
    postgresql.ENUM(*document_type.enums, name=document_type.name).drop(op.get_bind(), checkfirst=True)
