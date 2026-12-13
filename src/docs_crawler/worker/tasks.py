"""The crawl task: one message on the queue is one URL to crawl."""

import logging
import uuid
from dataclasses import asdict
from functools import cache
from typing import TypeIs, get_args

from redis import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy.exc import OperationalError

from docs_crawler.config import get_settings
from docs_crawler.crawler.browser_fetch import BrowserFetcher
from docs_crawler.crawler.fetch import make_client
from docs_crawler.crawler.frontier import Frontier
from docs_crawler.crawler.pipeline import (
    CrawlJob,
    PipelineDeps,
    RetryPolicy,
    crawl_page,
    give_up,
)
from docs_crawler.crawler.ratelimit import RateLimiter
from docs_crawler.crawler.robots_cache import RobotsCache
from docs_crawler.crawler.sites import site_configs
from docs_crawler.db.models import CrawlMode
from docs_crawler.db.session import create_db_engine, create_session_factory
from docs_crawler.processing.clean import Site
from docs_crawler.rag.indexing import index_job
from docs_crawler.worker.app import app, send_model_job

TASK_NAME = "docs_crawler.crawl_page"
logger = logging.getLogger(__name__)


# Errors that mean Postgres or Redis is unreachable for now. Celery runs the job again
# later, with growing waits, instead of losing it: the crawl pauses during an outage and
# goes on afterwards. Safe because a job that runs again changes nothing it already did.
INFRA_ERRORS = (OperationalError, RedisConnectionError, RedisTimeoutError)


@app.task(
    name=TASK_NAME,
    autoretry_for=INFRA_ERRORS,
    retry_backoff=True,  # 1 s, 2 s, 4 s, ... between tries
    retry_backoff_max=300,
    retry_jitter=True,
    max_retries=None,  # keep trying for as long as the outage lasts
)
def crawl_page_task(
    crawl_id: int,
    site: str,
    url: str,
    depth: int,
    max_pages: int,
    attempt: int = 0,
    mode: str = "full",
) -> str:
    """Crawl one URL; the arguments are a CrawlJob, flattened to JSON by `send_job`."""
    if not is_site(site):
        raise ValueError(f"unknown site {site!r} in a crawl job")
    if not is_mode(mode):
        raise ValueError(f"unknown crawl mode {mode!r} in a crawl job")
    job = CrawlJob(crawl_id, site, url, depth, max_pages, attempt, mode)
    deps = worker_deps()
    try:
        return str(crawl_page(job, deps).outcome)
    except INFRA_ERRORS:
        raise  # Celery tries again later (autoretry_for)
    except Exception as error:  # the task boundary: nothing above it can do better
        logger.exception("crawl=%s url=%s failed unexpectedly", job.crawl_id, job.url)
        return str(give_up(job, deps, error).outcome)


def is_site(value: str) -> TypeIs[Site]:
    return value in get_args(Site)


def is_mode(value: str) -> TypeIs[CrawlMode]:
    return value in get_args(CrawlMode)


def send_job(job: CrawlJob, delay_seconds: float = 0) -> None:
    """Put a job on the queue for any worker to take, after `delay_seconds`."""
    if delay_seconds > 0:
        crawl_page_task.apply_async(kwargs=asdict(job), countdown=delay_seconds)
    else:  # no countdown at all: a countdown of 0 would still mark it as a delayed job
        crawl_page_task.apply_async(kwargs=asdict(job))


def send_index_job(document_id: uuid.UUID, url: str) -> None:
    """Queue a new document version's index job for the model workers."""
    send_model_job(index_job(document_id, url))


@cache
def worker_deps() -> PipelineDeps:
    """Connections a worker process opens once and reuses for every job.

    Built on the first job, which runs in the process that does the work: a database
    or HTTP connection opened before Celery forks its child processes must not be shared.
    """
    settings = get_settings()
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    client = make_client(settings.crawler_user_agent)
    limiter = RateLimiter(redis)
    return PipelineDeps(
        session_factory=create_session_factory(create_db_engine(settings.database_url)),
        frontier=Frontier(redis),
        client=client,
        configs=site_configs(settings.testsite_url, settings.testsite_requests_per_second),
        send=send_job,
        robots=RobotsCache(redis, client, limiter),
        limiter=limiter,
        user_agent=settings.crawler_user_agent,
        retry=RetryPolicy(max_attempts=settings.crawler_max_attempts),
        browser=(
            BrowserFetcher(settings.browser_url, settings.crawler_user_agent)
            if settings.browser_url
            else None
        ),
        send_index=send_index_job,
        index_sites=frozenset(settings.index_sites),
    )
