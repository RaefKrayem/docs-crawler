import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from redis import Redis

from docs_crawler.crawler.ratelimit import RateLimiter, effective_rate

pytestmark = pytest.mark.integration


@pytest.fixture
def limiter(redis_client: Redis) -> RateLimiter:
    return RateLimiter(redis_client)


@pytest.fixture
def host(redis_client: Redis) -> Iterator[str]:
    """A host name no real crawl uses; its bucket is deleted afterwards."""
    host = f"{uuid4().hex}.test:8000"
    yield host
    redis_client.delete(f"ratelimit:{host}")


def test_a_full_bucket_gives_a_token_then_asks_to_wait(limiter: RateLimiter, host: str) -> None:
    assert limiter.acquire(host, rate=2, burst=1) == 0
    wait = limiter.acquire(host, rate=2, burst=1)
    assert 0.4 < wait <= 0.5  # one token every 0.5 s, minus the time since the first


def test_after_the_wait_a_token_is_there_again(limiter: RateLimiter, host: str) -> None:
    limiter.acquire(host, rate=10, burst=1)
    time.sleep(limiter.acquire(host, rate=10, burst=1))
    assert limiter.acquire(host, rate=10, burst=1) == 0


def test_burst_allows_that_many_requests_back_to_back(limiter: RateLimiter, host: str) -> None:
    waits = [limiter.acquire(host, rate=1, burst=3) for _ in range(4)]
    assert waits[:3] == [0, 0, 0]
    assert waits[3] > 0


def test_hosts_do_not_share_a_bucket(limiter: RateLimiter, host: str, redis_client: Redis) -> None:
    other = f"other-{host}"
    try:
        assert limiter.acquire(host, rate=1, burst=1) == 0
        assert limiter.acquire(other, rate=1, burst=1) == 0
    finally:
        redis_client.delete(f"ratelimit:{other}")


def test_many_workers_together_stay_under_the_rate(limiter: RateLimiter, host: str) -> None:
    """20 threads ask as fast as they can for 3 s; the host must see at most 5 per second."""
    rate, burst, seconds = 5.0, 1, 3.0
    deadline = time.monotonic() + seconds

    def worker() -> int:
        taken = 0
        while time.monotonic() < deadline:
            wait = limiter.acquire(host, rate=rate, burst=burst)
            if wait == 0:
                taken += 1
            else:
                time.sleep(min(wait, max(0.0, deadline - time.monotonic())))
        return taken

    with ThreadPoolExecutor(max_workers=20) as pool:
        total = sum(pool.map(lambda _: worker(), range(20)))

    assert rate * seconds - 2 <= total <= rate * seconds + burst


def test_a_bad_rate_is_refused(limiter: RateLimiter, host: str) -> None:
    with pytest.raises(ValueError, match="rate must be"):
        limiter.acquire(host, rate=0, burst=1)


@pytest.mark.parametrize(
    ("crawl_delay", "expected"),
    [(None, 2.0), (0, 2.0), (1.0, 1.0), (10.0, 0.1), (0.1, 2.0)],
)
def test_crawl_delay_can_only_slow_the_crawler_down(
    crawl_delay: float | None, expected: float
) -> None:
    assert effective_rate(2.0, crawl_delay) == pytest.approx(expected)
