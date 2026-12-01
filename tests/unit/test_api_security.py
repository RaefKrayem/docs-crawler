from datetime import UTC, datetime, timedelta

import jwt
import pytest

from docs_crawler.api.security import (
    TokenError,
    hash_password,
    hash_token,
    make_access_token,
    new_refresh_token,
    read_access_token,
    verify_password,
)

SECRET = "s" * 32
MINUTES = timedelta(minutes=15)


def test_a_password_matches_only_its_own_hash() -> None:
    stored = hash_password("correct horse battery")
    assert stored.startswith("$argon2id$")
    assert verify_password(stored, "correct horse battery")
    assert not verify_password(stored, "wrong horse battery")


def test_a_broken_hash_is_a_mismatch_not_a_crash() -> None:
    assert not verify_password("not-a-hash", "anything")


def test_an_access_token_names_the_user_and_role() -> None:
    claims = read_access_token(make_access_token(7, "viewer", SECRET, MINUTES), SECRET)
    assert (claims.user_id, claims.role) == (7, "viewer")


def test_an_expired_access_token_is_refused() -> None:
    old = datetime.now(UTC) - timedelta(hours=1)
    with pytest.raises(TokenError):
        read_access_token(make_access_token(7, "viewer", SECRET, MINUTES, now=old), SECRET)


def test_a_token_signed_with_another_secret_is_refused() -> None:
    with pytest.raises(TokenError):
        read_access_token(make_access_token(7, "admin", "x" * 32, MINUTES), SECRET)


def test_a_token_whose_role_was_changed_is_refused() -> None:
    token = make_access_token(7, "viewer", SECRET, MINUTES)
    header, _original_payload, signature = token.split(".")
    forged = jwt.encode(
        {**jwt.decode(token, options={"verify_signature": False}), "role": "admin"}, "y" * 32
    )
    with pytest.raises(TokenError):
        read_access_token(f"{header}.{forged.split('.')[1]}.{signature}", SECRET)


def test_a_token_without_a_role_is_refused() -> None:
    token = jwt.encode({"sub": "7", "exp": datetime.now(UTC) + MINUTES}, SECRET, algorithm="HS256")
    with pytest.raises(TokenError):
        read_access_token(token, SECRET)


def test_refresh_tokens_are_random_and_stored_as_hashes() -> None:
    first, second = new_refresh_token(), new_refresh_token()
    assert first != second
    assert len(hash_token(first)) == 64
    assert hash_token(first) == hash_token(first)
    assert first not in hash_token(first)
