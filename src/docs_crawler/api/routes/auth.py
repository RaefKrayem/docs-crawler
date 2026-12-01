"""Login, refresh, logout and "who am I".

Login sets two HttpOnly, SameSite=Strict cookies: a short access token (a JWT) and a long
refresh token (random, stored only as a hash). Refreshing swaps the refresh token for a
new one; a refresh token used a second time means someone else has a copy, so every
login of that user is ended.
"""

import math
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from docs_crawler.api.deps import (
    ACCESS_COOKIE,
    REFRESH_COOKIE,
    RedisDep,
    SessionDep,
    SettingsDep,
    UserDep,
)
from docs_crawler.api.security import (
    dummy_hash,
    hash_password,
    hash_token,
    make_access_token,
    new_refresh_token,
    verify_password,
)
from docs_crawler.api.settings import ApiSettings
from docs_crawler.crawler.ratelimit import RateLimiter
from docs_crawler.db.models import RefreshToken, Role, User

router = APIRouter(prefix="/auth", tags=["auth"])

API_PATH = "/api"  # the access cookie goes with every API call
REFRESH_PATH = "/api/auth"  # the refresh cookie only with /api/auth/... calls
WRONG_LOGIN = "Wrong username or password."  # the same for unknown users: no user probing


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=100, examples=["admin"])
    password: str = Field(min_length=1, max_length=200)


class Me(BaseModel):
    id: int
    username: str
    role: Role


def seed_users(session: Session, settings: ApiSettings) -> None:
    """Create or update the admin and viewer from the settings (passwords stored hashed)."""
    wanted: list[tuple[str, str, Role]] = [
        (settings.admin_username, settings.admin_password.get_secret_value(), "admin"),
        (settings.viewer_username, settings.viewer_password.get_secret_value(), "viewer"),
    ]
    for username, password, role in wanted:
        user = session.execute(select(User).where(User.username == username)).scalar_one_or_none()
        if user is None:
            session.add(User(username=username, password_hash=hash_password(password), role=role))
        elif user.role != role or not verify_password(user.password_hash, password):
            user.password_hash, user.role = hash_password(password), role


@router.post("/login", summary="Log in; sets the session cookies")
def login(
    form: Login, response: Response, session: SessionDep, settings: SettingsDep, redis: RedisDep
) -> Me:
    attempts = settings.login_attempts_per_minute
    wait = RateLimiter(redis).acquire(f"login:{form.username.lower()}", attempts / 60, attempts)
    if wait > 0:
        raise HTTPException(
            429,
            "Too many login attempts: wait and try again.",
            {"Retry-After": str(math.ceil(wait))},
        )
    user = session.execute(select(User).where(User.username == form.username)).scalar_one_or_none()
    if user is None:
        verify_password(dummy_hash(), form.password)  # takes as long as a real check
        raise HTTPException(401, WRONG_LOGIN)
    if not verify_password(user.password_hash, form.password):
        raise HTTPException(401, WRONG_LOGIN)
    _start_session(response, session, user, settings)
    session.commit()
    return _me(user)


@router.post(
    "/refresh",
    response_model=Me,
    summary="Swap the refresh cookie for a new pair of session cookies",
)
def refresh(
    request: Request, response: Response, session: SessionDep, settings: SettingsDep
) -> Me | JSONResponse:
    token = request.cookies.get(REFRESH_COOKIE)
    if not token:
        raise HTTPException(401, "Not logged in.")
    stored = session.execute(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(token)).with_for_update()
    ).scalar_one_or_none()
    now = datetime.now(UTC)
    if stored is None or stored.expires_at <= now:
        raise HTTPException(401, "Your session expired: log in again.")
    if stored.revoked_at is not None:
        # Already swapped or logged out: whoever sends it again has a stolen copy.
        _revoke_all(session, stored.user_id, now)
        session.commit()
        return _logged_out(401, "This session was ended: log in again.")
    user = session.get_one(User, stored.user_id)
    new = _start_session(response, session, user, settings)
    stored.revoked_at, stored.replaced_by_id = now, new.id
    session.commit()
    return _me(user)


@router.post("/logout", status_code=204, summary="End the session and clear its cookies")
def logout(request: Request, session: SessionDep) -> Response:
    token = request.cookies.get(REFRESH_COOKIE)
    if token:
        session.execute(
            update(RefreshToken)
            .where(RefreshToken.token_hash == hash_token(token), RefreshToken.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC))
        )
        session.commit()
    return _logged_out(204)


@router.get("/me", summary="The logged-in user")
def me(user: UserDep) -> Me:
    return _me(user)


def _start_session(
    response: Response, session: Session, user: User, settings: ApiSettings
) -> RefreshToken:
    """Set both cookies for `user` and store the new refresh token's hash."""
    access_lifetime = timedelta(minutes=settings.access_token_minutes)
    refresh_lifetime = timedelta(days=settings.refresh_token_days)
    secret = settings.jwt_secret.get_secret_value()
    token = new_refresh_token()
    stored = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(token),
        expires_at=datetime.now(UTC) + refresh_lifetime,
    )
    session.add(stored)
    session.flush()  # gives it an id, for the token it replaces
    _set_cookie(
        response,
        ACCESS_COOKIE,
        make_access_token(user.id, user.role, secret, access_lifetime),
        access_lifetime,
        API_PATH,
        settings,
    )
    _set_cookie(response, REFRESH_COOKIE, token, refresh_lifetime, REFRESH_PATH, settings)
    return stored


def _set_cookie(
    response: Response, name: str, value: str, lifetime: timedelta, path: str, settings: ApiSettings
) -> None:
    response.set_cookie(
        name,
        value,
        max_age=int(lifetime.total_seconds()),
        path=path,
        httponly=True,  # page scripts cannot read it, so an injected script cannot steal it
        samesite="strict",  # never sent with requests other sites make
        secure=settings.cookie_secure,
    )


def _revoke_all(session: Session, user_id: int, now: datetime) -> None:
    session.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )


def _logged_out(status_code: int, detail: str | None = None) -> JSONResponse:
    """A response that clears both cookies (an HTTPException could not)."""
    response = JSONResponse({"detail": detail} if detail else None, status_code=status_code)
    response.delete_cookie(ACCESS_COOKIE, path=API_PATH)
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_PATH)
    return response


def _me(user: User) -> Me:
    return Me.model_validate({"id": user.id, "username": user.username, "role": user.role})
