"""The shared per-host rate limit: a token bucket in Redis, used by every worker.

Each host has one bucket holding up to `burst` tokens, refilled at `rate` tokens per
second. A fetch takes one token. The check-and-take is one Lua script, so no other worker
can act in between, and it reads the time from Redis, so workers whose clocks differ
still share one clock. Together, all workers never exceed the rate: adding workers makes
a crawl faster only while the site's limit is not reached (assignment rule R27). A sleep
inside each worker would not do this: 4 workers would send 4 times the traffic.
"""

from typing import Final

from redis import Redis

# A host's bucket disappears an hour after its last request; it is rebuilt full.
BUCKET_TTL_SECONDS: Final = 3600

# KEYS[1] = bucket; ARGV[1] = rate (tokens per second), ARGV[2] = burst, ARGV[3] = ttl
# Returns the seconds to wait as a string (Lua numbers become integers in a reply):
# "0" means a token was taken; otherwise nothing was taken, ask again after the wait.
_ACQUIRE: Final = """
local time = redis.call('TIME')
local now = tonumber(time[1]) + tonumber(time[2]) / 1000000
local rate = tonumber(ARGV[1])
local burst = tonumber(ARGV[2])
local state = redis.call('HMGET', KEYS[1], 'tokens', 'updated')
local tokens = tonumber(state[1]) or burst
local updated = tonumber(state[2]) or now
tokens = math.min(burst, tokens + math.max(0, now - updated) * rate)
local wait = 0
if tokens >= 1 then
  tokens = tokens - 1
else
  wait = (1 - tokens) / rate
end
redis.call('HSET', KEYS[1], 'tokens', tostring(tokens), 'updated', tostring(now))
redis.call('EXPIRE', KEYS[1], ARGV[3])
return tostring(wait)
"""


class RateLimiter:
    """Token buckets per host, shared by all workers through Redis."""

    def __init__(self, client: Redis) -> None:
        self._acquire = client.register_script(_ACQUIRE)

    def acquire(self, host: str, rate: float, burst: int) -> float:
        """Take a token for `host` and return 0, or return the seconds to wait for one.

        `host` is the URL's host and port ("docs.python.org", "testsite:8000"): every
        site on the same host shares its bucket.
        """
        if rate <= 0 or burst < 1:
            raise ValueError(f"rate must be > 0 and burst >= 1, not {rate} and {burst}")
        wait = self._acquire(keys=[_bucket(host)], args=[rate, burst, BUCKET_TTL_SECONDS])
        return float(wait)


def effective_rate(site_rate: float, crawl_delay: float | None) -> float:
    """The slower of the site's configured rate and its robots.txt Crawl-delay."""
    if crawl_delay is None or crawl_delay <= 0:
        return site_rate
    return min(site_rate, 1 / crawl_delay)


def _bucket(host: str) -> str:
    return f"ratelimit:{host}"
