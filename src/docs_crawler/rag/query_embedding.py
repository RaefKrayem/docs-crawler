"""Embedding a search question on the model worker, never inside an API request.

The API looks for the question's vector in the Redis cache first. On a miss it queues an
`embed_query` task on the `ask` queue (the model worker reads it, and a search is as
interactive as an ask) and waits for the reply on a Redis list of its own, at most
`timeout` seconds. The worker embeds the question, caching the vector as asks do, and
pushes the vector, or why there is none, onto that list.

A search that has stopped waiting has no use for a late vector, so the task expires with
the wait, and a failed call is neither retried nor dead-lettered: the search falls back to
keyword matches.
"""

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, cast

from pydantic import BaseModel
from redis import Redis

from docs_crawler.llm.errors import ModelCallError
from docs_crawler.llm.interface import Embedder
from docs_crawler.rag.search import cached_query_vector, query_cache_key, query_vector

logger = logging.getLogger(__name__)

EMBED_QUERY_TASK: Final = "docs_crawler.embed_query"
QUERY_QUEUE: Final = "ask"
# A search waits for the question's vector at most this long, then uses keywords only.
QUERY_EMBED_TIMEOUT_SECONDS: Final = 10.0
# ... and the worker waits at most this long for a turn under the shared model rate limit.
QUERY_RATE_WAIT_SECONDS: Final = 2.0
REPLY_SECONDS: Final = 60  # a reply the search stopped waiting for is deleted after this
# One BLPOP waits at most this long: the Redis client gives up on a read after its socket
# timeout (5 s by default), so a single 10 s BLPOP would fail.
WAIT_SLICE_SECONDS: Final = 1.0

# Queue the task: the question, the reply list, and seconds until the task expires.
SendQueryJob = Callable[[str, str, float], None]


class QueryReply(BaseModel):
    """What the worker pushes onto the reply list: a vector, or why there is none."""

    vector: list[float] | None = None
    error: str | None = None


@dataclass(frozen=True)
class QueuedQueryEmbedder:
    """The API's side: the question's vector from the cache, or from a model worker."""

    redis: Redis
    send: SendQueryJob
    model: str
    dimensions: int
    timeout: float = QUERY_EMBED_TIMEOUT_SECONDS

    def vector(self, question: str) -> tuple[list[float] | None, str | None]:
        """The question's vector, or None and the reason it has none."""
        key = query_cache_key(self.model, self.dimensions, question)
        cached = cached_query_vector(self.redis, key)
        if cached is not None:
            return cached, None
        reply_to = f"query-embedding-reply:{uuid.uuid4()}"
        self.send(question, reply_to, self.timeout)
        reply = self._wait_for_reply(reply_to)
        if reply is None:
            return None, (
                f"no model worker embedded the question within {self.timeout:g} s: "
                "keyword search only"
            )
        return reply.vector, reply.error

    def _wait_for_reply(self, reply_to: str) -> QueryReply | None:
        deadline = time.monotonic() + self.timeout
        while (left := deadline - time.monotonic()) > 0:
            wait = min(left, WAIT_SLICE_SECONDS)
            # Sync client, so not an Awaitable: (list name, value), or None after `wait`.
            popped = cast(tuple[str, str] | None, self.redis.blpop([reply_to], timeout=wait))
            if popped is not None:
                return QueryReply.model_validate_json(popped[1])
        return None


def embed_and_reply(redis: Redis, embedder: Embedder, question: str, reply_to: str) -> None:
    """The worker's side: embed the question and reply, with the error if the call fails."""
    try:
        reply = QueryReply(vector=query_vector(redis, embedder, question))
    except ModelCallError as error:
        logger.warning("search question not embedded: %s", error)
        reply = QueryReply(error=str(error))
    push_reply(redis, reply_to, reply)


def push_reply(redis: Redis, reply_to: str, reply: QueryReply) -> None:
    with redis.pipeline() as pipe:
        pipe.rpush(reply_to, reply.model_dump_json())
        pipe.expire(reply_to, REPLY_SECONDS)
        pipe.execute()
