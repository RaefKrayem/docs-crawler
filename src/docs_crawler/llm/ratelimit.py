"""The shared model rate limit: one token bucket in Redis for every model call.

It reuses the Phase 1 per-host bucket (`crawler.ratelimit`): all model workers, and the
API answering questions, take their tokens from the same bucket, so together they stay
under the provider's requests-per-minute limit however many workers run. Waiting for a
token here is not the "sleep in each worker" that R27 rules out: the bucket is shared,
so the sleep only waits for this worker's turn.
"""

import time
from collections.abc import Callable
from typing import Final

from docs_crawler.crawler.ratelimit import RateLimiter
from docs_crawler.llm.errors import ModelRateLimitedError

MODEL_BUCKET: Final = "model-api"
# A longer wait is not slept through: the job goes back to the queue, freeing the worker.
MAX_SLEEP_SECONDS: Final = 10.0


class ModelRateLimit:
    """A Throttle: call it before each model request to take a token from the bucket."""

    def __init__(
        self,
        limiter: RateLimiter,
        requests_per_minute: int,
        sleep: Callable[[float], None] = time.sleep,
        *,
        max_total_wait: float | None = None,
    ) -> None:
        """`max_total_wait` caps the time spent waiting over all tries, for callers that
        someone is waiting on (a search): busy workers can take every token for minutes."""
        if requests_per_minute < 1:
            raise ValueError(f"requests_per_minute must be >= 1, not {requests_per_minute}")
        self._limiter = limiter
        self._rate = requests_per_minute / 60
        self._sleep = sleep
        self._max_total_wait = max_total_wait

    def __call__(self) -> None:
        """Return once a token is taken; raise ModelRateLimitedError if that is far off."""
        waited = 0.0
        while (wait := self._limiter.acquire(MODEL_BUCKET, self._rate, burst=1)) > 0:
            if wait > MAX_SLEEP_SECONDS or self._too_long(waited + wait):
                raise ModelRateLimitedError(wait)
            self._sleep(wait)
            waited += wait

    def _too_long(self, total_wait: float) -> bool:
        return self._max_total_wait is not None and total_wait > self._max_total_wait
