from collections.abc import Iterator
from pathlib import Path

import pytest

from docs_crawler.config import SettingsError, get_settings

URL = "postgresql+psycopg://crawler:secret@localhost:5432/docs_crawler"


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Run each test in an empty folder with no DATABASE_URL, so the real .env is never read."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def write_env_file(text: str) -> None:
    Path(".env").write_text(text, encoding="utf-8")


def test_reads_database_url_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", URL)
    assert get_settings().database_url == URL


def test_reads_database_url_from_env_file_and_ignores_other_keys() -> None:
    write_env_file(f"POSTGRES_PASSWORD=x\nDATABASE_URL={URL}\nREDIS_PORT=6379\n")
    assert get_settings().database_url == URL


def test_environment_variable_wins_over_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    write_env_file("DATABASE_URL=postgresql+psycopg://from-file/db\n")
    monkeypatch.setenv("DATABASE_URL", URL)
    assert get_settings().database_url == URL


def test_settings_are_read_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", URL)
    first = get_settings()
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://other/db")
    assert get_settings() is first


def test_missing_database_url_names_the_variable_and_the_fix() -> None:
    with pytest.raises(SettingsError, match=r"DATABASE_URL: Field required.*\.env\.example"):
        get_settings()


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("", id="empty"),
        pytest.param("postgresql://crawler@localhost/db", id="no-driver"),
        pytest.param("postgresql+psycopg2://crawler@localhost/db", id="psycopg2"),
        pytest.param("sqlite:///crawler.db", id="other-database"),
    ],
)
def test_rejects_urls_without_the_psycopg_driver(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("DATABASE_URL", url)
    with pytest.raises(SettingsError, match="DATABASE_URL"):
        get_settings()
