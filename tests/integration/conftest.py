"""Fixtures for tests against the real Postgres at DATABASE_URL (migrated to head).

Each test runs inside one transaction that is rolled back at the end, so tests leave no
data behind and never see each other's rows, even on a database that holds real crawls.
"""

from collections.abc import Iterator

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from docs_crawler.config import get_settings
from docs_crawler.db.session import create_db_engine


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    engine = create_db_engine(get_settings().database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with engine.connect() as connection:
        transaction = connection.begin()
        # A commit or rollback inside the test only ends a savepoint, never the outer
        # transaction, so the final rollback always removes everything the test wrote.
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()
            transaction.rollback()
