"""Login, refresh, logout and roles against the real database (rolled back) and Redis."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from pydantic import SecretStr
from redis import Redis
from sqlalchemy import select
from sqlalchemy.orm import Session

from docs_crawler.api.app import create_app
from docs_crawler.api.deps import get_redis, get_session, require_role
from docs_crawler.api.routes.auth import seed_users
from docs_crawler.api.security import make_access_token, verify_password
from docs_crawler.api.settings import ApiSettings
from docs_crawler.db.models import RefreshToken, User

pytestmark = pytest.mark.integration

SUFFIX = uuid4().hex[:8]  # usernames no real user has
SETTINGS = ApiSettings(
    jwt_secret="s" * 32,
    admin_username=f"admin-{SUFFIX}",
    admin_password="admin-password-1",
    viewer_username=f"viewer-{SUFFIX}",
    viewer_password="viewer-password-1",
)
ADMIN = {"username": SETTINGS.admin_username, "password": "admin-password-1"}
VIEWER = {"username": SETTINGS.viewer_username, "password": "viewer-password-1"}


@pytest.fixture
def client(session: Session, redis_client: Redis) -> Iterator[TestClient]:
    app = create_app(SETTINGS)
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_redis] = lambda: redis_client

    @app.get("/api/test/admin-only")
    def admin_only(user: User = Depends(require_role("admin"))) -> dict[str, str]:  # noqa: B008
        return {"hello": user.username}

    seed_users(session, SETTINGS)
    session.flush()
    yield TestClient(app)
    redis_client.delete(
        *(f"ratelimit:login:{name}" for name in (ADMIN["username"], VIEWER["username"]))
    )


def put_cookie(client: TestClient, name: str, value: str, path: str) -> None:
    """Replace a cookie the server set. The jar files cookies of the host "testserver"
    under "testserver.local", so a cookie set for "testserver" would be a second one,
    never sent."""
    client.cookies.set(name, value, domain="testserver.local", path=path)


def test_without_a_login_nothing_is_shown(client: TestClient) -> None:
    assert client.get("/api/auth/me").status_code == 401


def test_a_wrong_password_and_an_unknown_user_get_the_same_answer(client: TestClient) -> None:
    wrong = client.post("/api/auth/login", json={**ADMIN, "password": "wrong-password"})
    unknown = client.post("/api/auth/login", json={"username": f"nobody-{SUFFIX}", "password": "x"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_login_sets_safe_cookies_and_me_answers(client: TestClient) -> None:
    answer = client.post("/api/auth/login", json=VIEWER)

    assert answer.status_code == 200
    assert answer.json()["role"] == "viewer"
    cookies = answer.headers.get_list("set-cookie")
    access = next(c for c in cookies if c.startswith("access_token="))
    refresh = next(c for c in cookies if c.startswith("refresh_token="))
    for cookie in (access, refresh):
        assert "HttpOnly" in cookie
        assert "SameSite=strict" in cookie
    assert "Path=/api;" in access
    assert "Path=/api/auth;" in refresh
    assert client.get("/api/auth/me").json()["username"] == VIEWER["username"]


def test_an_expired_session_is_renewed_with_the_refresh_cookie(client: TestClient) -> None:
    me = client.post("/api/auth/login", json=VIEWER).json()
    expired = make_access_token(
        me["id"],
        "viewer",
        "s" * 32,
        timedelta(minutes=15),
        now=datetime.now(UTC) - timedelta(hours=1),
    )
    put_cookie(client, "access_token", expired, "/api")
    assert client.get("/api/auth/me").status_code == 401

    assert client.post("/api/auth/refresh").status_code == 200
    assert client.get("/api/auth/me").status_code == 200


def test_a_refresh_token_works_once_and_reusing_it_ends_every_session(
    client: TestClient, session: Session
) -> None:
    client.post("/api/auth/login", json=VIEWER)
    first = client.cookies.get("refresh_token", path="/api/auth")
    assert client.post("/api/auth/refresh").status_code == 200
    second = client.cookies.get("refresh_token", path="/api/auth")
    assert second != first

    put_cookie(client, "refresh_token", first or "", "/api/auth")
    stolen = client.post("/api/auth/refresh")
    assert stolen.status_code == 401
    put_cookie(client, "refresh_token", second or "", "/api/auth")
    assert client.post("/api/auth/refresh").status_code == 401  # the real one ended too

    viewer = session.execute(select(User).where(User.username == VIEWER["username"])).scalar_one()
    tokens = session.execute(
        select(RefreshToken).where(RefreshToken.user_id == viewer.id)
    ).scalars()
    assert all(token.revoked_at is not None for token in tokens)


def test_after_logout_the_refresh_cookie_is_useless(client: TestClient) -> None:
    client.post("/api/auth/login", json=VIEWER)
    refresh = client.cookies.get("refresh_token", path="/api/auth")

    assert client.post("/api/auth/logout").status_code == 204

    put_cookie(client, "refresh_token", refresh or "", "/api/auth")
    assert client.post("/api/auth/refresh").status_code == 401


def test_too_many_login_attempts_are_refused_for_a_while(client: TestClient) -> None:
    codes = [
        client.post("/api/auth/login", json={**ADMIN, "password": "wrong-password"}).status_code
        for _ in range(6)
    ]
    assert codes == [401] * 5 + [429]
    blocked = client.post("/api/auth/login", json=ADMIN)
    assert blocked.status_code == 429  # even the right password, until it cools down
    assert int(blocked.headers["Retry-After"]) >= 1


def test_a_viewer_is_refused_where_only_an_admin_may_go(client: TestClient) -> None:
    client.post("/api/auth/login", json=VIEWER)
    assert client.get("/api/test/admin-only").status_code == 403

    client.post("/api/auth/login", json=ADMIN)
    assert client.get("/api/test/admin-only").json() == {"hello": ADMIN["username"]}


def test_seeding_updates_a_changed_password(session: Session) -> None:
    seed_users(session, SETTINGS)
    # model_copy does not validate, so the new password must already be a SecretStr
    changed = SETTINGS.model_copy(update={"viewer_password": SecretStr("a-new-password-2")})
    seed_users(session, changed)
    viewer = session.execute(select(User).where(User.username == VIEWER["username"])).scalar_one()
    assert verify_password(viewer.password_hash, "a-new-password-2")
