"""Settings read from environment variables, or from a `.env` file in the working directory.

A real environment variable wins over the same name in `.env`, so containers can override
what a developer's `.env` says. See `.env.example` for every setting.
"""

from functools import lru_cache
from typing import Annotated, get_args

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from docs_crawler.processing.clean import Site

# The only driver installed is psycopg 3. A plain "postgresql://" URL makes SQLAlchemy load
# psycopg2, which fails later with a confusing import error, so it is rejected up front.
DATABASE_URL_PREFIX = "postgresql+psycopg://"
REDIS_URL_PREFIXES = ("redis://", "rediss://")
BROKER_URL_PREFIXES = ("amqp://", "amqps://")  # RabbitMQ
HTTP_URL_PREFIXES = ("http://", "https://")
BROWSER_URL_PREFIXES = ("ws://", "wss://")  # Playwright's run-server
# Sites must be able to reach whoever runs the crawler (R13): an e-mail or a web page.
CONTACT_MARKERS = ("mailto:", "http://", "https://")
# Qwen's OpenAI-compatible API in Alibaba Cloud's international (Singapore) region.
QWEN_INTERNATIONAL_URL = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"


class SettingsError(RuntimeError):
    """A setting is missing or invalid; the message says which one and how to fix it."""


def _require_prefix(value: str, prefixes: tuple[str, ...]) -> str:
    if not value.startswith(prefixes):
        raise ValueError(f"must start with {' or '.join(map(repr, prefixes))}")
    return value


class Settings(BaseSettings):
    # .env also holds values only Docker Compose reads (POSTGRES_PASSWORD, ...), so
    # unknown keys are ignored instead of rejected.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = Field(min_length=1)
    redis_url: str = Field(min_length=1)
    broker_url: str = Field(min_length=1)
    crawler_user_agent: str = Field(min_length=1)
    testsite_url: str = Field(min_length=1)
    # The crawler's speed on the testsite, shared by all workers. High by default so tests
    # and the benchmark are fast; the politeness demo sets 1.
    testsite_requests_per_second: float = Field(default=20.0, gt=0)
    # Tries per URL before it becomes a dead letter (429, 5xx, timeouts, refused).
    crawler_max_attempts: int = Field(default=4, ge=1)
    # The shared browser for sites that need JavaScript (DevDocs). Without it, those
    # sites cannot be crawled; every other site works.
    browser_url: str | None = None
    # Phase 2 models. Without a key everything starts, and only a model call fails, with
    # a message naming the missing setting. SecretStr keeps the key out of logs and reprs.
    qwen_api_key: SecretStr | None = None
    qwen_base_url: str = QWEN_INTERNATIONAL_URL
    llm_answer_model: str = Field(default="qwen3.8-flash", min_length=1)
    llm_extract_model: str = Field(default="qwen3.8-flash", min_length=1)
    embed_model: str = Field(default="text-embedding-v4", min_length=1)
    # All model calls together, from every worker and the API (one shared Redis bucket).
    # Keep it under the provider's limit for the account.
    model_requests_per_minute: int = Field(default=60, ge=1)
    # A question is refused without asking the model when even its closest chunk is
    # further than this (cosine distance, 0 to 2). Tuned on the evaluation questions.
    answer_max_distance: float = Field(default=0.5, gt=0, le=2)
    # Sites whose new page versions the crawl workers send to be indexed (chunked and
    # embedded) as soon as they are saved, comma-separated; empty: none. The testsite's
    # made-up pages are left out unless a demo adds it.
    index_sites: Annotated[tuple[Site, ...], NoDecode] = ("python_docs", "devdocs", "mdn")

    @field_validator("index_sites", mode="before")
    @classmethod
    def _split_sites(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        sites = [site.strip() for site in value.split(",") if site.strip()]
        unknown = sorted(set(sites) - set(get_args(Site)))
        if unknown:
            raise ValueError(
                f"unknown site(s) {', '.join(unknown)}; use {', '.join(get_args(Site))}"
            )
        return tuple(dict.fromkeys(sites))

    @field_validator("qwen_api_key")
    @classmethod
    def _empty_key_is_no_key(cls, value: SecretStr | None) -> SecretStr | None:
        # Compose passes QWEN_API_KEY="" when .env has none; treat it as not set.
        return value if value is not None and value.get_secret_value().strip() else None

    @field_validator("qwen_base_url")
    @classmethod
    def _is_http_url(cls, value: str) -> str:
        return _require_prefix(value, HTTP_URL_PREFIXES).rstrip("/")

    @field_validator("database_url")
    @classmethod
    def _uses_psycopg_driver(cls, value: str) -> str:
        return _require_prefix(value, (DATABASE_URL_PREFIX,))

    @field_validator("redis_url")
    @classmethod
    def _is_redis_url(cls, value: str) -> str:
        return _require_prefix(value, REDIS_URL_PREFIXES)

    @field_validator("broker_url")
    @classmethod
    def _is_amqp_url(cls, value: str) -> str:
        return _require_prefix(value, BROKER_URL_PREFIXES)

    @field_validator("browser_url")
    @classmethod
    def _is_websocket_url(cls, value: str | None) -> str | None:
        return None if value is None else _require_prefix(value, BROWSER_URL_PREFIXES)

    @field_validator("crawler_user_agent")
    @classmethod
    def _names_a_contact(cls, value: str) -> str:
        if not any(marker in value for marker in CONTACT_MARKERS):
            raise ValueError(
                "must name a contact, e.g. 'DocsCrawler/1.0 (+https://…; mailto:you@…)'"
            )
        return value

    @field_validator("testsite_url")
    @classmethod
    def _is_http_url_without_trailing_slash(cls, value: str) -> str:
        # Stored without the slash, so f"{testsite_url}/docs/1" never has two.
        return _require_prefix(value, HTTP_URL_PREFIXES).rstrip("/")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the settings, read once per process.

    Raises SettingsError naming every missing or invalid variable.
    """
    try:
        return Settings()
    except ValidationError as error:
        raise settings_error(error) from error


def settings_error(error: ValidationError) -> SettingsError:
    """A SettingsError naming each invalid variable, from a settings class's errors."""
    problems = "; ".join(
        f"{'.'.join(str(part) for part in issue['loc']).upper()}: {issue['msg']}"
        for issue in error.errors()
    )
    return SettingsError(
        f"Invalid settings ({problems}). Set them in the environment or in .env "
        "(copy .env.example to start)."
    )
