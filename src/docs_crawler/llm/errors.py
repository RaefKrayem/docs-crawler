"""Model call failures, classified with the Phase 1 retry rules.

A job that calls a model looks only at `outcome`: RETRY (429, 5xx, timeouts, refused
connections) goes back to the queue after a backoff of at least `retry_after`; FAIL goes
to the dead-letter queue at once, because trying again would give the same answer.
"""

from datetime import UTC, datetime

from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError

from docs_crawler.crawler.retry import Outcome, classify, parse_retry_after


class ModelCallError(Exception):
    """A model call that did not give a usable answer."""

    def __init__(
        self,
        message: str,
        *,
        outcome: Outcome,
        status: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.outcome = outcome
        self.status = status
        self.retry_after = retry_after


class ModelNotConfiguredError(ModelCallError):
    """A setting the model needs (the API key) is missing: no retry can fix that."""

    def __init__(self, message: str) -> None:
        super().__init__(message, outcome=Outcome.FAIL)


class ModelOutputRejectedError(ModelCallError):
    """The model answered, but not in the required shape (cut off, refused, invalid JSON)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, outcome=Outcome.FAIL)


class ModelRateLimitedError(ModelCallError):
    """The shared model rate limit has no token for a while: run the job again later.

    Not a failed attempt: nothing was sent, so the job keeps its attempt count.
    """

    def __init__(self, wait_seconds: float) -> None:
        super().__init__(
            f"model rate limit: next call allowed in {wait_seconds:.1f} s",
            outcome=Outcome.RETRY,
            retry_after=wait_seconds,
        )
        self.wait_seconds = wait_seconds


def from_api_error(error: APIError) -> ModelCallError:
    """Classify an error from the `openai` library like a failed fetch."""
    if isinstance(error, APIStatusError):
        retry_after = parse_retry_after(
            error.response.headers.get("retry-after"), datetime.now(UTC)
        )
        return ModelCallError(
            f"HTTP {error.status_code}: {error.message}",
            outcome=classify(error.status_code, None),
            status=error.status_code,
            retry_after=retry_after,
        )
    # APITimeoutError is a kind of APIConnectionError, so it is checked first.
    if isinstance(error, APITimeoutError):
        return ModelCallError(f"timeout: {error}", outcome=classify(None, TimeoutError()))
    if isinstance(error, APIConnectionError):
        return ModelCallError(f"no connection: {error}", outcome=classify(None, ConnectionError()))
    return ModelCallError(f"{type(error).__name__}: {error}", outcome=Outcome.FAIL)
