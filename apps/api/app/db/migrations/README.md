# Database Migrations

Schema changes are tracked with Alembic. Run `alembic upgrade head` from `apps/api` to apply them.

The initial revision verifies that the PostgreSQL instance can enable `pgvector`. Future document, version, section, and chunk tables must be added as new revisions rather than by editing the initial migration.
