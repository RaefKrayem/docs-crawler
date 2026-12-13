"""The shared model rate limit, with a fake bucket instead of Redis."""

import pytest

from docs_crawler.crawler.ratelimit import RateLimiter
from docs_crawler.llm.errors import ModelRateLimitedError
from docs_crawler.llm.ratelimit import MODEL_BUCKET, ModelRateLimit


class FakeBucket(RateLimiter):
    """Answers `acquire` with the given waits, in order, and records how it was asked."""

    def __init__(self, *waits: float) -> None:
        self.waits = list(waits)
        self.asked: list[tuple[str, float, int]] = []

    def acquire(self, host: str, rate: float, burst: int) -> float:
        self.asked.append((host, rate, burst))
        return self.waits.pop(0)


def test_a_free_token_is_taken_without_waiting() -> None:
    bucket = FakeBucket(0.0)
    slept: list[float] = []
    ModelRateLimit(bucket, requests_per_minute=120, sleep=slept.append)()
    assert (bucket.asked, slept) == ([(MODEL_BUCKET, 2.0, 1)], [])


def test_a_short_wait_is_slept_and_the_token_taken_after() -> None:
    bucket = FakeBucket(0.4, 0.0)
    slept: list[float] = []
    ModelRateLimit(bucket, requests_per_minute=60, sleep=slept.append)()
    assert (len(bucket.asked), slept) == (2, [0.4])


def test_a_long_wait_sends_the_job_back_instead_of_holding_the_worker() -> None:
    bucket = FakeBucket(45.0)
    slept: list[float] = []
    with pytest.raises(ModelRateLimitedError) as error:
        ModelRateLimit(bucket, requests_per_minute=60, sleep=slept.append)()
    assert (error.value.wait_seconds, slept) == (45.0, [])


def test_a_caller_with_a_total_wait_limit_gives_up_once_it_is_used() -> None:
    bucket = FakeBucket(0.8, 0.8, 0.8, 0.0)  # busy workers keep taking the next token
    slept: list[float] = []
    limit = ModelRateLimit(bucket, requests_per_minute=60, sleep=slept.append, max_total_wait=2)
    with pytest.raises(ModelRateLimitedError):
        limit()
    assert slept == [0.8, 0.8]


def test_a_rate_below_one_per_minute_is_refused() -> None:
    with pytest.raises(ValueError, match="requests_per_minute"):
        ModelRateLimit(FakeBucket(), requests_per_minute=0)
