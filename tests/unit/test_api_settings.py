from collections.abc import Iterator
from pathlib import Path

import pytest

from docs_crawler.api.settings import get_api_settings
from docs_crawler.config import SettingsError

VALID = {
    "JWT_SECRET": "s" * 32,
    "ADMIN_USERNAME": "admin",
    "ADMIN_PASSWORD": "admin-password-1",
    "VIEWER_USERNAME": "viewer",
    "VIEWER_PASSWORD": "viewer-password-1",
}


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    monkeypatch.chdir(tmp_path)  # no .env here
    for name, value in VALID.items():
        monkeypatch.setenv(name, value)
    get_api_settings.cache_clear()
    yield
    get_api_settings.cache_clear()


def test_valid_settings_are_read_with_safe_defaults() -> None:
    settings = get_api_settings()
    assert settings.jwt_secret.get_secret_value() == "s" * 32
    assert (settings.cookie_secure, settings.access_token_minutes) == (False, 15)
    assert "admin-password-1" not in repr(settings)  # secrets never show in logs


@pytest.mark.parametrize(
    ("name", "value"),
    [
        pytest.param("JWT_SECRET", "too-short", id="short-secret"),
        pytest.param("ADMIN_PASSWORD", "short", id="short-admin-password"),
        pytest.param("VIEWER_PASSWORD", "", id="empty-viewer-password"),
        pytest.param("ADMIN_USERNAME", "", id="no-admin"),
    ],
)
def test_a_weak_or_missing_value_is_refused_by_name(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(SettingsError, match=name):
        get_api_settings()


def test_admin_and_viewer_must_be_two_different_users(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VIEWER_USERNAME", "admin")
    with pytest.raises(SettingsError, match="must differ"):
        get_api_settings()
