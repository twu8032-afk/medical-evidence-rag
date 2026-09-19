"""Safety checks for the database integration-test harness."""

from urllib.parse import urlparse


TEST_DATABASE_NAME = "medical_rag_test"


def assert_test_database_url(database_url: str) -> None:
    """Refuse destructive test setup unless the target is the dedicated test DB."""
    parsed = urlparse(database_url)
    database_name = parsed.path.removeprefix("/")
    if database_name != TEST_DATABASE_NAME:
        raise ValueError(
            f"Database harness only permits {TEST_DATABASE_NAME!r}; received {database_name!r}."
        )
