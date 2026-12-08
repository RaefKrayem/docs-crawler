"""The checks behind GET /health: can the API reach what the crawler needs, right now?

Each check answers within a couple of seconds and turns a failure into "down" (False, or
None for the queue), so /health itself never hangs or crashes.
"""

from typing import Protocol, cast

from amqp.exceptions import AMQPError, NotFound
from kombu import Connection, Queue
from kombu.exceptions import KombuError
from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from docs_crawler.worker.app import app as celery_app

CRAWL_QUEUE = "celery"  # Celery's default queue, where crawl jobs wait
TIMEOUT_SECONDS = 2.0
WORKER_PING_SECONDS = 1.0
BROKER_ERRORS = (OSError, AMQPError, KombuError)


class HealthProbe(Protocol):
    def database(self) -> bool: ...
    def redis(self) -> bool: ...
    def queue_length(self, queue: str) -> int | None: ...  # None: RabbitMQ is unreachable
    def active_workers(self) -> int: ...


class LiveProbe:
    """Checks the real services."""

    def __init__(
        self, session_factory: sessionmaker[Session], redis: Redis, broker_url: str
    ) -> None:
        self._session_factory = session_factory
        self._redis = redis
        self._broker_url = broker_url

    def database(self) -> bool:
        try:
            with self._session_factory() as session:
                session.execute(text("SELECT 1"))
        except SQLAlchemyError:
            return False
        return True

    def redis(self) -> bool:
        try:
            return bool(self._redis.ping())
        except RedisError:
            return False

    def queue_length(self, queue: str) -> int | None:
        """Jobs waiting in `queue` (a passive declare only reads its count)."""
        try:
            with Connection(self._broker_url, connect_timeout=TIMEOUT_SECONDS) as connection:
                declared_queue = Queue(queue, channel=connection.default_channel)
                # kombu-stubs says str | None, but with RabbitMQ (py-amqp) this is the
                # server's answer: (queue name, waiting messages, consumers).
                declared = cast(tuple[str, int, int], declared_queue.queue_declare(passive=True))
                _, messages, _ = declared
        except NotFound:
            return 0  # no worker has declared the queue yet, so nothing waits in it
        except BROKER_ERRORS:
            return None
        return int(messages)

    def active_workers(self) -> int:
        """Workers that answer a ping within a second."""
        try:
            answers = celery_app.control.inspect(timeout=WORKER_PING_SECONDS).ping()
        except BROKER_ERRORS:
            return 0
        return len(answers or {})
