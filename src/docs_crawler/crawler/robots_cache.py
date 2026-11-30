"""robots.txt for each site, fetched about once an hour and shared by all workers.

The raw answer (status and body) is cached in Redis, not the parsed rules, so every
worker parses the same file the same way with `RobotsPolicy.from_response`.
"""

import json
import time
from typing import Final
from urllib.parse import urlsplit

import httpx2
from redis import Redis

from docs_crawler.crawler.ratelimit import RateLimiter
from docs_crawler.crawler.robots import RobotsPolicy
from docs_crawler.crawler.sites import SiteConfig

ROBOTS_TTL_SECONDS: Final = 3600
# A robots.txt that failed (5xx, 429, no answer) blocks the whole site; asking again
# after a few minutes keeps a short outage from blocking it for an hour.
FAILED_ROBOTS_TTL_SECONDS: Final = 300
# RFC 9309 asks crawlers to read at least 500 KiB of a robots.txt; the rest is ignored.
MAX_ROBOTS_CHARS: Final = 512_000
# Errors that mean "no answer": network problems and redirect loops.
_FETCH_ERRORS = (OSError, httpx2.HTTPError)


class RobotsCache:
    """robots.txt policies, cached in Redis per site (scheme, host and port)."""

    def __init__(self, redis: Redis, client: httpx2.Client, limiter: RateLimiter) -> None:
        """`redis` must be created with decode_responses=True."""
        self._redis = redis
        self._client = client
        self._limiter = limiter

    def policy(self, url: str, config: SiteConfig) -> RobotsPolicy:
        """Return the robots.txt policy for `url`'s site, fetching it if not cached.

        The fetch takes a token from the site's rate limit first: it is a request too.
        """
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        cached = self._redis.get(_key(origin))
        if cached is not None:
            answer = json.loads(cached)
            return RobotsPolicy.from_response(answer["status"], answer["body"])
        status, body = self._fetch(origin, parts.netloc, config)
        policy = RobotsPolicy.from_response(status, body)
        ttl = ROBOTS_TTL_SECONDS if _is_lasting(status) else FAILED_ROBOTS_TTL_SECONDS
        self._redis.set(_key(origin), json.dumps({"status": status, "body": body}), ex=ttl)
        return policy

    def _fetch(self, origin: str, host: str, config: SiteConfig) -> tuple[int | None, str]:
        """GET /robots.txt; (None, "") when the site did not answer."""
        while (wait := self._limiter.acquire(host, config.requests_per_second, config.burst)) > 0:
            time.sleep(wait)  # once an hour per site, so waiting here is fine
        try:
            response = self._client.get(f"{origin}/robots.txt")
        except _FETCH_ERRORS:
            return None, ""
        return response.status_code, response.text[:MAX_ROBOTS_CHARS]


def _is_lasting(status: int | None) -> bool:
    """True for a real answer worth keeping an hour: the rules (2xx) or no file (4xx)."""
    return status is not None and (200 <= status < 300 or (400 <= status < 500 and status != 429))


def _key(origin: str) -> str:
    return f"robots:{origin}"
