from collections.abc import Iterator
from pathlib import Path

import pytest

from docs_crawler.config import SettingsError, get_settings

URL = "postgresql+psycopg://crawler:secret@localhost:5432/docs_crawler"
UA = "DocsCrawler/1.0 (+https://github.com/RaefKrayem/docs-crawler; mailto:you@example.com)"
VALID = {
    "DATABASE_URL": URL,
    "REDIS_URL": "redis://:secret@127.0.0.1:6379/0",
    "BROKER_URL": "amqp://crawler:secret@127.0.0.1:5672//",
    "CRAWLER_USER_AGENT": UA,
    "TESTSITE_URL": "http://127.0.0.1:8080",
}
OPTIONAL = [
    "TESTSITE_REQUESTS_PER_SECOND",
    "CRAWLER_MAX_ATTEMPTS",
    "BROWSER_URL",
    "QWEN_API_KEY",
    "QWEN_BASE_URL",
    "LLM_ANSWER_MODEL",
    "LLM_EXTRACT_MODEL",
    "EMBED_MODEL",
    "MODEL_REQUESTS_PER_MINUTE",
    "ANSWER_MAX_DISTANCE",
    "INDEX_SITES",
]


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Run each test in an empty folder with no settings, so the real .env is never read."""
    monkeypatch.chdir(tmp_path)
    for name in [*VALID, *OPTIONAL]:
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def valid_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in VALID.items():
        monkeypatch.setenv(name, value)


def write_env_file(settings: dict[str, str], extra: str = "") -> None:
    lines = [f'{name}="{value}"' for name, value in settings.items()]
    Path(".env").write_text(extra + "\n".join(lines) + "\n", encoding="utf-8")


@pytest.mark.usefixtures("valid_env")
def test_reads_every_setting_from_the_environment() -> None:
    settings = get_settings()
    assert settings.database_url == URL
    assert settings.redis_url == VALID["REDIS_URL"]
    assert settings.broker_url == VALID["BROKER_URL"]
    assert settings.crawler_user_agent == UA
    assert settings.testsite_url == VALID["TESTSITE_URL"]


def test_reads_env_file_and_ignores_other_keys() -> None:
    write_env_file(VALID, extra="POSTGRES_PASSWORD=x\nREDIS_PORT=6379\n")
    assert get_settings().database_url == URL


def test_environment_variable_wins_over_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    write_env_file(VALID | {"DATABASE_URL": "postgresql+psycopg://from-file/db"})
    monkeypatch.setenv("DATABASE_URL", URL)
    assert get_settings().database_url == URL


@pytest.mark.usefixtures("valid_env")
def test_settings_are_read_once(monkeypatch: pytest.MonkeyPatch) -> None:
    first = get_settings()
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://other/db")
    assert get_settings() is first


def test_missing_settings_are_all_named_with_the_fix() -> None:
    with pytest.raises(
        SettingsError, match=r"DATABASE_URL: Field required.*\.env\.example"
    ) as error:
        get_settings()
    for name in VALID:
        assert f"{name}: Field required" in str(error.value)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        pytest.param("DATABASE_URL", "", id="database-empty"),
        pytest.param("DATABASE_URL", "postgresql://crawler@localhost/db", id="database-no-driver"),
        pytest.param("DATABASE_URL", "postgresql+psycopg2://crawler@localhost/db", id="psycopg2"),
        pytest.param("DATABASE_URL", "sqlite:///crawler.db", id="other-database"),
        pytest.param("REDIS_URL", "127.0.0.1:6379", id="redis-no-scheme"),
        pytest.param("BROKER_URL", "redis://127.0.0.1:6379/0", id="broker-not-rabbitmq"),
        pytest.param("TESTSITE_URL", "127.0.0.1:8080", id="testsite-no-scheme"),
        pytest.param("CRAWLER_USER_AGENT", "DocsCrawler/1.0", id="user-agent-no-contact"),
        pytest.param("CRAWLER_USER_AGENT", "DocsCrawler/1.0 (you@example.com)", id="bare-email"),
    ],
)
@pytest.mark.usefixtures("valid_env")
def test_rejects_an_invalid_value_and_names_it(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(SettingsError, match=name):
        get_settings()


@pytest.mark.parametrize(
    "user_agent",
    [
        pytest.param("DocsCrawler/1.0 (mailto:you@example.com)", id="email"),
        pytest.param("DocsCrawler/1.0 (+https://example.com/crawler)", id="web-page"),
    ],
)
@pytest.mark.usefixtures("valid_env")
def test_accepts_an_email_or_a_web_page_as_contact(
    monkeypatch: pytest.MonkeyPatch, user_agent: str
) -> None:
    monkeypatch.setenv("CRAWLER_USER_AGENT", user_agent)
    assert get_settings().crawler_user_agent == user_agent


@pytest.mark.usefixtures("valid_env")
def test_testsite_url_loses_its_trailing_slash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TESTSITE_URL", "http://testsite:8000/")
    assert get_settings().testsite_url == "http://testsite:8000"


@pytest.mark.usefixtures("valid_env")
def test_the_testsite_speed_has_a_fast_default_and_can_be_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert get_settings().testsite_requests_per_second == 20.0
    get_settings.cache_clear()
    monkeypatch.setenv("TESTSITE_REQUESTS_PER_SECOND", "1")
    assert get_settings().testsite_requests_per_second == 1.0


@pytest.mark.usefixtures("valid_env")
def test_a_testsite_speed_of_zero_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TESTSITE_REQUESTS_PER_SECOND", "0")
    with pytest.raises(SettingsError, match="TESTSITE_REQUESTS_PER_SECOND"):
        get_settings()


@pytest.mark.usefixtures("valid_env")
def test_max_attempts_defaults_to_four_and_must_be_positive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert get_settings().crawler_max_attempts == 4
    get_settings.cache_clear()
    monkeypatch.setenv("CRAWLER_MAX_ATTEMPTS", "0")
    with pytest.raises(SettingsError, match="CRAWLER_MAX_ATTEMPTS"):
        get_settings()


@pytest.mark.usefixtures("valid_env")
def test_the_browser_is_optional_and_must_be_a_websocket_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert get_settings().browser_url is None
    get_settings.cache_clear()
    monkeypatch.setenv("BROWSER_URL", "ws://browser:3000/")
    assert get_settings().browser_url == "ws://browser:3000/"
    get_settings.cache_clear()
    monkeypatch.setenv("BROWSER_URL", "http://browser:3000/")
    with pytest.raises(SettingsError, match="BROWSER_URL"):
        get_settings()


@pytest.mark.usefixtures("valid_env")
def test_the_model_settings_default_to_qwen_without_a_key() -> None:
    settings = get_settings()
    assert settings.qwen_api_key is None
    assert settings.qwen_base_url == "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
    assert (settings.llm_answer_model, settings.llm_extract_model, settings.embed_model) == (
        "qwen3.8-flash",
        "qwen3.8-flash",
        "text-embedding-v4",
    )
    assert settings.model_requests_per_minute == 60


@pytest.mark.usefixtures("valid_env")
@pytest.mark.parametrize("value", ["", "   "])
def test_an_empty_qwen_key_counts_as_no_key(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("QWEN_API_KEY", value)  # what compose passes when .env has none
    assert get_settings().qwen_api_key is None


@pytest.mark.usefixtures("valid_env")
def test_the_qwen_key_is_kept_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QWEN_API_KEY", "sk-real-secret")
    settings = get_settings()
    assert settings.qwen_api_key is not None
    assert settings.qwen_api_key.get_secret_value() == "sk-real-secret"
    assert "sk-real-secret" not in repr(settings)


@pytest.mark.usefixtures("valid_env")
def test_the_qwen_url_must_be_http_and_loses_its_trailing_slash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("QWEN_BASE_URL", "https://qwen.example/v1/")
    assert get_settings().qwen_base_url == "https://qwen.example/v1"
    get_settings.cache_clear()
    monkeypatch.setenv("QWEN_BASE_URL", "ftp://qwen.example/v1")
    with pytest.raises(SettingsError, match="QWEN_BASE_URL"):
        get_settings()


@pytest.mark.usefixtures("valid_env")
def test_index_sites_default_to_the_documentation_sites() -> None:
    assert get_settings().index_sites == ("python_docs", "devdocs", "mdn")


@pytest.mark.usefixtures("valid_env")
@pytest.mark.parametrize(
    ("value", "sites"),
    [
        ("mdn, testsite,mdn", ("mdn", "testsite")),
        ("", ()),
    ],
)
def test_index_sites_are_read_as_a_comma_separated_list(
    monkeypatch: pytest.MonkeyPatch, value: str, sites: tuple[str, ...]
) -> None:
    monkeypatch.setenv("INDEX_SITES", value)
    assert get_settings().index_sites == sites


@pytest.mark.usefixtures("valid_env")
def test_an_unknown_index_site_is_refused_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INDEX_SITES", "mdn,wikipedia")
    with pytest.raises(SettingsError, match=r"unknown site.*wikipedia"):
        get_settings()
