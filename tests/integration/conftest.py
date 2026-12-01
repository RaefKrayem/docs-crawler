"""Fixtures for tests against the real Postgres at DATABASE_URL (migrated to head) and the
real Redis at REDIS_URL.

Each database test runs inside one transaction that is rolled back at the end, so tests
leave no data behind and never see each other's rows, even on a database that holds real
crawls. Redis tests use crawl ids no real crawl has and delete their keys afterwards.
"""

import random
from collections.abc import Iterator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from redis import Redis
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from docs_crawler.api.app import create_app
from docs_crawler.api.deps import get_redis, get_session
from docs_crawler.api.routes.auth import seed_users
from docs_crawler.api.settings import ApiSettings
from docs_crawler.config import get_settings
from docs_crawler.crawler.frontier import Frontier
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


@pytest.fixture(scope="session")
def redis_client() -> Iterator[Redis]:
    client = Redis.from_url(get_settings().redis_url, decode_responses=True)
    client.ping()  # fail here, clearly, if Redis is down or the password is wrong
    yield client
    client.close()


@pytest.fixture
def frontier(redis_client: Redis) -> Frontier:
    return Frontier(redis_client)


@pytest.fixture
def crawl_id(redis_client: Redis) -> Iterator[int]:
    """A crawl id far above any real one; its Redis keys are deleted after the test."""
    crawl_id = random.randrange(10**12, 10**13)
    yield crawl_id
    keys = list(redis_client.scan_iter(f"crawl:{crawl_id}:*"))
    if keys:
        redis_client.delete(*keys)


# --- the API, with a logged-in viewer ---

API_SETTINGS = ApiSettings(
    jwt_secret="s" * 32,
    admin_username=f"admin-{uuid4().hex[:8]}",
    admin_password="admin-password-1",
    viewer_username=f"viewer-{uuid4().hex[:8]}",
    viewer_password="viewer-password-1",
)


def api_client(session: Session, redis_client: Redis, username: str, password: str) -> TestClient:
    """The API on the test's rolled-back session, logged in as `username`."""
    app = create_app(API_SETTINGS)
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_redis] = lambda: redis_client
    seed_users(session, API_SETTINGS)
    session.flush()
    client = TestClient(app)
    login = {"username": username, "password": password}
    assert client.post("/api/auth/login", json=login).status_code == 200
    return client


@pytest.fixture
def viewer(session: Session, redis_client: Redis) -> Iterator[TestClient]:
    yield api_client(session, redis_client, API_SETTINGS.viewer_username, "viewer-password-1")
    redis_client.delete(f"ratelimit:login:{API_SETTINGS.viewer_username}")


@pytest.fixture
def admin(session: Session, redis_client: Redis) -> Iterator[TestClient]:
    yield api_client(session, redis_client, API_SETTINGS.admin_username, "admin-password-1")
    redis_client.delete(f"ratelimit:login:{API_SETTINGS.admin_username}")
