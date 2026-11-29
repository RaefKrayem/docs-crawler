"""Settings read from environment variables, or from a `.env` file in the working directory.

A real environment variable wins over the same name in `.env`, so containers can override
what a developer's `.env` says. See `.env.example` for every setting.
"""

from functools import lru_cache

from pydantic import Field, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The only driver installed is psycopg 3. A plain "postgresql://" URL makes SQLAlchemy load
# psycopg2, which fails later with a confusing import error, so it is rejected up front.
DATABASE_URL_PREFIX = "postgresql+psycopg://"


class SettingsError(RuntimeError):
    """A setting is missing or invalid; the message says which one and how to fix it."""


class Settings(BaseSettings):
    # .env also holds values only Docker Compose reads (POSTGRES_PASSWORD, ...), so
    # unknown keys are ignored instead of rejected.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = Field(min_length=1)

    @field_validator("database_url")
    @classmethod
    def _uses_psycopg_driver(cls, value: str) -> str:
        if not value.startswith(DATABASE_URL_PREFIX):
            raise ValueError(f"must start with {DATABASE_URL_PREFIX!r}")
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the settings, read once per process.

    Raises SettingsError naming every missing or invalid variable.
    """
    try:
        return Settings()
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in issue['loc']).upper()}: {issue['msg']}"
            for issue in error.errors()
        )
        raise SettingsError(
            f"Invalid settings ({problems}). Set them in the environment or in .env "
            "(copy .env.example to start)."
        ) from error
