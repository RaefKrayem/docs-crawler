"""Settings only the API needs: the signing secret, the two users, cookie and token rules.

Kept apart from the crawler's `Settings`, so workers and the crawler's tests do not need
them. Read from the environment or `.env`, like every other setting.
"""

from functools import lru_cache

from pydantic import Field, SecretStr, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from docs_crawler.config import settings_error

MIN_SECRET_LENGTH = 32  # HS256 needs a key at least as long as its 256-bit hash
MIN_PASSWORD_LENGTH = 12


class ApiSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    jwt_secret: SecretStr = Field(min_length=MIN_SECRET_LENGTH)
    admin_username: str = Field(min_length=1)
    admin_password: SecretStr = Field(min_length=MIN_PASSWORD_LENGTH)
    viewer_username: str = Field(min_length=1)
    viewer_password: SecretStr = Field(min_length=MIN_PASSWORD_LENGTH)
    # Secure cookies are only sent over HTTPS; the local stack runs on plain HTTP.
    cookie_secure: bool = False
    access_token_minutes: int = Field(default=15, ge=1)
    refresh_token_days: int = Field(default=7, ge=1)
    login_attempts_per_minute: int = Field(default=5, ge=1)
    # Each question costs a model call, so one user can ask only this many a minute.
    asks_per_minute: int = Field(default=10, ge=1)

    @model_validator(mode="after")
    def _two_different_users(self) -> "ApiSettings":
        if self.admin_username == self.viewer_username:
            raise ValueError("ADMIN_USERNAME and VIEWER_USERNAME must differ")
        return self


@lru_cache(maxsize=1)
def get_api_settings() -> ApiSettings:
    """Return the API settings, read once; raises SettingsError naming what is wrong."""
    try:
        return ApiSettings()
    except ValidationError as error:
        raise settings_error(error) from error
