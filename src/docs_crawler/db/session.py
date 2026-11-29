"""The one place that opens database connections.

Usage:
    engine = create_db_engine(get_settings().database_url)
    sessions = create_session_factory(engine)
    with sessions.begin() as session:  # commits at the end, rolls back on an exception
        ...
"""

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

CONNECT_TIMEOUT_SECONDS = 10


def create_db_engine(database_url: str) -> Engine:
    """Create the engine (a connection pool); no connection is opened until first use."""
    return create_engine(
        database_url,
        # Test each pooled connection before use, so a worker that outlived a Postgres
        # restart gets a fresh connection instead of an error.
        pool_pre_ping=True,
        # Fail fast with an error instead of hanging when the database is unreachable.
        connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS},
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Return a factory for sessions bound to `engine`."""
    # expire_on_commit=False keeps loaded rows readable after commit, e.g. to log a saved
    # document's id, without a second query.
    return sessionmaker(engine, expire_on_commit=False)
