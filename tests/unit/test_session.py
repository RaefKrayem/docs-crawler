from sqlalchemy.orm import Session

from docs_crawler.db.session import create_db_engine, create_session_factory

# Port 1 on localhost has nothing listening: creating the engine must not try to connect.
UNREACHABLE = "postgresql+psycopg://crawler:secret@127.0.0.1:1/docs_crawler"


def test_engine_uses_psycopg_and_does_not_connect_on_creation() -> None:
    engine = create_db_engine(UNREACHABLE)
    try:
        assert engine.dialect.driver == "psycopg"
        assert engine.url.render_as_string(hide_password=True) == (
            "postgresql+psycopg://crawler:***@127.0.0.1:1/docs_crawler"
        )
    finally:
        engine.dispose()


def test_session_factory_makes_sessions_bound_to_the_engine() -> None:
    engine = create_db_engine(UNREACHABLE)
    try:
        with create_session_factory(engine)() as session:
            assert isinstance(session, Session)
            assert session.get_bind() is engine
    finally:
        engine.dispose()
