"""Enforce immutable vector snapshot membership.

Revision ID: 0007_vector_snapshot_membership
Revises: 0006_vector_index_snapshot
Create Date: 2026-09-20
"""

from alembic import op


revision = "0007_vector_snapshot_membership"
down_revision = "0006_vector_index_snapshot"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION ensure_chunk_embedding_snapshot_membership() RETURNS trigger AS $$
        BEGIN
          IF NOT EXISTS (
            SELECT 1
            FROM chunks AS chunk
            JOIN index_document_versions AS snapshot
              ON snapshot.document_version_id = chunk.document_version_id
            WHERE chunk.id = NEW.chunk_id
              AND snapshot.index_version_id = NEW.index_version_id
          ) THEN
            RAISE EXCEPTION 'chunk embedding must belong to a document version frozen by its index snapshot';
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE FUNCTION prevent_published_snapshot_append() RETURNS trigger AS $$
        BEGIN
          IF EXISTS (
            SELECT 1 FROM index_versions
            WHERE id = NEW.index_version_id AND status = 'published'
          ) THEN
            RAISE EXCEPTION 'published index snapshots are immutable';
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER chunk_embedding_snapshot_membership
          BEFORE INSERT ON chunk_embeddings
          FOR EACH ROW EXECUTE FUNCTION ensure_chunk_embedding_snapshot_membership()
        """
    )
    op.execute(
        """
        CREATE TRIGGER index_document_versions_published_append_immutable
          BEFORE INSERT ON index_document_versions
          FOR EACH ROW EXECUTE FUNCTION prevent_published_snapshot_append()
        """
    )
    op.execute(
        """
        CREATE TRIGGER chunk_embeddings_published_append_immutable
          BEFORE INSERT ON chunk_embeddings
          FOR EACH ROW EXECUTE FUNCTION prevent_published_snapshot_append()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER chunk_embeddings_published_append_immutable ON chunk_embeddings")
    op.execute("DROP TRIGGER index_document_versions_published_append_immutable ON index_document_versions")
    op.execute("DROP TRIGGER chunk_embedding_snapshot_membership ON chunk_embeddings")
    op.execute("DROP FUNCTION prevent_published_snapshot_append()")
    op.execute("DROP FUNCTION ensure_chunk_embedding_snapshot_membership()")
