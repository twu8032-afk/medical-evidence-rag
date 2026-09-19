import pytest

from app.db.testing import assert_test_database_url


def test_database_harness_rejects_non_test_database():
    with pytest.raises(ValueError, match="medical_rag_test"):
        assert_test_database_url("postgresql+asyncpg://user:password@localhost:5432/medical_rag")


def test_database_harness_accepts_dedicated_test_database():
    assert_test_database_url("postgresql+asyncpg://user:password@localhost:5432/medical_rag_test")
