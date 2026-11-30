from collections.abc import Callable, Iterator
from uuid import uuid4

import httpx2
import pytest
from redis import Redis

from docs_crawler.crawler.fetch import make_client
from docs_crawler.crawler.ratelimit import RateLimiter
from docs_crawler.crawler.robots_cache import (
    FAILED_ROBOTS_TTL_SECONDS,
    ROBOTS_TTL_SECONDS,
    RobotsCache,
)
from docs_crawler.crawler.sites import SiteConfig

pytestmark = pytest.mark.integration

UA = "DocsCrawler/1.0 (+https://github.com/RaefKrayem/docs-crawler)"
RULES = "User-agent: *\nDisallow: /private/\n"

Handler = Callable[[httpx2.Request], httpx2.Response]


@pytest.fixture
def host(redis_client: Redis) -> Iterator[str]:
    """A host no real crawl uses; its cached robots.txt and bucket are deleted afterwards."""
    host = f"{uuid4().hex}.test"
    yield host
    redis_client.delete(f"robots:http://{host}", f"ratelimit:{host}")


def config_for(host: str) -> SiteConfig:
    return SiteConfig(
        site="testsite",
        seeds=(f"http://{host}/docs/1",),
        allowed_prefixes=(f"http://{host}/",),
        max_pages=10,
        max_depth=5,
        requests_per_second=50,
    )


def cache_with(redis_client: Redis, handler: Handler) -> tuple[RobotsCache, list[str]]:
    """A cache whose site answers with `handler`, and the list of paths it was asked for."""
    asked: list[str] = []

    def counting(request: httpx2.Request) -> httpx2.Response:
        asked.append(request.url.path)
        return handler(request)

    client = make_client(UA, httpx2.MockTransport(counting))
    return RobotsCache(redis_client, client, RateLimiter(redis_client)), asked


def answer(status: int, body: str = "") -> Handler:
    return lambda request: httpx2.Response(status, text=body)


def test_robots_txt_is_fetched_once_and_then_read_from_redis(
    redis_client: Redis, host: str
) -> None:
    cache, asked = cache_with(redis_client, answer(200, RULES))
    config = config_for(host)

    first = cache.policy(f"http://{host}/docs/1", config)
    second = cache.policy(f"http://{host}/private/x", config)

    assert asked == ["/robots.txt"]
    assert first.allows(f"http://{host}/docs/1", UA)
    assert not second.allows(f"http://{host}/private/x", UA)
    assert int(redis_client.ttl(f"robots:http://{host}")) > ROBOTS_TTL_SECONDS - 60


def test_a_cached_file_is_shared_with_another_worker(redis_client: Redis, host: str) -> None:
    first_worker, _ = cache_with(redis_client, answer(200, RULES))
    second_worker, asked = cache_with(redis_client, answer(500))
    first_worker.policy(f"http://{host}/", config_for(host))

    policy = second_worker.policy(f"http://{host}/private/x", config_for(host))

    assert asked == []  # the second worker used the first worker's copy
    assert not policy.allows(f"http://{host}/private/x", UA)


def test_no_robots_txt_allows_everything(redis_client: Redis, host: str) -> None:
    cache, _ = cache_with(redis_client, answer(404))
    assert cache.policy(f"http://{host}/", config_for(host)).allows(f"http://{host}/any", UA)


@pytest.mark.parametrize("status", [500, 503, 429])
def test_a_failing_robots_txt_blocks_the_site_for_a_few_minutes(
    redis_client: Redis, host: str, status: int
) -> None:
    cache, _ = cache_with(redis_client, answer(status))

    policy = cache.policy(f"http://{host}/", config_for(host))

    assert not policy.allows(f"http://{host}/docs/1", UA)
    assert 0 < int(redis_client.ttl(f"robots:http://{host}")) <= FAILED_ROBOTS_TTL_SECONDS


def test_a_site_that_does_not_answer_is_blocked_for_a_few_minutes(
    redis_client: Redis, host: str
) -> None:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused")

    cache, _ = cache_with(redis_client, refuse)

    assert not cache.policy(f"http://{host}/", config_for(host)).allows(f"http://{host}/", UA)
    assert int(redis_client.ttl(f"robots:http://{host}")) <= FAILED_ROBOTS_TTL_SECONDS


def test_fetching_robots_txt_takes_a_token_from_the_site(redis_client: Redis, host: str) -> None:
    cache, _ = cache_with(redis_client, answer(404))
    cache.policy(f"http://{host}/", config_for(host))
    assert redis_client.exists(f"ratelimit:{host}")
