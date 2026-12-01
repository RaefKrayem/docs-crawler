"""Passwords and tokens.

Passwords are stored as Argon2id hashes. The access token is a short-lived JWT (HS256)
naming the user and role. The refresh token is a random string the server keeps only as
a SHA-256 hash, so a copy of the database cannot be used to log in.
"""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from typing import Final

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

ALGORITHM: Final = "HS256"
ACCESS: Final = "access"

_hasher = PasswordHasher()  # Argon2id with the library's recommended costs


class TokenError(ValueError):
    """An access token that is missing a field, expired, or not signed by us."""


@dataclass(frozen=True)
class AccessClaims:
    user_id: int
    role: str


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


@cache
def dummy_hash() -> str:
    """A hash to check unknown usernames against, so they take as long as known ones."""
    return hash_password(secrets.token_urlsafe(16))


def make_access_token(
    user_id: int, role: str, secret: str, lifetime: timedelta, now: datetime | None = None
) -> str:
    issued = now or datetime.now(UTC)
    claims = {
        "sub": str(user_id),
        "role": role,
        "type": ACCESS,
        "iat": issued,
        "exp": issued + lifetime,
    }
    return jwt.encode(claims, secret, algorithm=ALGORITHM)


def read_access_token(token: str, secret: str) -> AccessClaims:
    """Check the signature and expiry; raises TokenError for any problem."""
    try:
        claims = jwt.decode(
            token, secret, algorithms=[ALGORITHM], options={"require": ["exp", "sub", "role"]}
        )
        if claims.get("type") != ACCESS:
            raise TokenError("not an access token")
        return AccessClaims(user_id=int(claims["sub"]), role=str(claims["role"]))
    except (jwt.InvalidTokenError, ValueError) as error:
        raise TokenError(str(error)) from error


def new_refresh_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
