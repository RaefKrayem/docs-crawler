"""The crawl frontier: which URLs of a crawl were queued and which are finished.

It lives in Redis, the one store every worker shares. Each crawl has two sets:

- `crawl:{id}:seen` holds every URL ever queued. A URL gets in once, so only one worker
  ever queues it (the shared "seen" set), and the set never grows past the page cap.
- `crawl:{id}:done` holds every URL whose job has finished.

A job adds its page's links to `seen` before it adds its own URL to `done`, so the sets
are the same size only when no job is left: that is when the crawl is finished.

Both changes run as Lua scripts. Redis runs a script without letting any other command in
between, so two workers can never both see "not seen yet" or both take the last slot.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from redis import Redis

# Keys live a week after the crawl's last activity, so old crawls do not fill Redis.
KEY_TTL_SECONDS: Final = 7 * 24 * 3600

# KEYS[1] = seen set; ARGV[1] = url, ARGV[2] = max pages, ARGV[3] = ttl
_CLAIM: Final = """
if redis.call('SISMEMBER', KEYS[1], ARGV[1]) == 1 then return 'seen' end
if redis.call('SCARD', KEYS[1]) >= tonumber(ARGV[2]) then return 'full' end
redis.call('SADD', KEYS[1], ARGV[1])
redis.call('EXPIRE', KEYS[1], ARGV[3])
return 'new'
"""

# KEYS[1] = seen set, KEYS[2] = done set; ARGV[1] = url, ARGV[2] = ttl
_MARK_DONE: Final = """
if redis.call('SISMEMBER', KEYS[1], ARGV[1]) == 0 then
  return redis.error_reply('marked done but never claimed: ' .. ARGV[1])
end
redis.call('SADD', KEYS[2], ARGV[1])
redis.call('EXPIRE', KEYS[1], ARGV[2])
redis.call('EXPIRE', KEYS[2], ARGV[2])
return redis.call('SCARD', KEYS[1]) - redis.call('SCARD', KEYS[2])
"""


class Claim(StrEnum):
    NEW = "new"  # first time: the caller queues the URL
    SEEN = "seen"  # already queued, by this worker or another one
    FULL = "full"  # the crawl reached its page cap; the URL is not queued


@dataclass(frozen=True)
class FrontierCounts:
    seen: int
    done: int

    @property
    def remaining(self) -> int:
        return self.seen - self.done


class Frontier:
    """Claims and completions of crawl URLs, shared by all workers through Redis."""

    def __init__(self, client: Redis) -> None:
        """`client` must be created with decode_responses=True (see `from_url`)."""
        self._client = client
        self._claim = client.register_script(_CLAIM)
        self._mark_done = client.register_script(_MARK_DONE)

    @classmethod
    def from_url(cls, redis_url: str) -> "Frontier":
        return cls(Redis.from_url(redis_url, decode_responses=True))

    def claim(self, crawl_id: int, url: str, max_pages: int) -> Claim:
        """Add `url` to the crawl's seen set unless it is there or the set is full."""
        result = self._claim(keys=[_seen(crawl_id)], args=[url, max_pages, KEY_TTL_SECONDS])
        return Claim(str(result))

    def mark_done(self, crawl_id: int, url: str) -> int:
        """Record that `url`'s job finished; return how many claimed URLs are not done.

        Marking the same URL twice counts once, so a job that runs again is harmless.
        Raises redis.ResponseError if `url` was never claimed: that is a bug, not a state.
        """
        keys = [_seen(crawl_id), _done(crawl_id)]
        return int(self._mark_done(keys=keys, args=[url, KEY_TTL_SECONDS]))

    def reopen(self, crawl_id: int, url: str) -> None:
        """Make a done URL not done again, for a job an admin sends back (dead letters).

        It stays in the seen set, so the crawl counts it as remaining until it is done.
        """
        self._client.srem(_done(crawl_id), url)

    def is_done(self, crawl_id: int, url: str) -> bool:
        return bool(self._client.sismember(_done(crawl_id), url))

    def counts(self, crawl_id: int) -> FrontierCounts:
        with self._client.pipeline(transaction=True) as pipe:
            pipe.scard(_seen(crawl_id))
            pipe.scard(_done(crawl_id))
            seen, done = pipe.execute()
        return FrontierCounts(seen=int(seen), done=int(done))


def _seen(crawl_id: int) -> str:
    return f"crawl:{crawl_id}:seen"


def _done(crawl_id: int) -> str:
    return f"crawl:{crawl_id}:done"
