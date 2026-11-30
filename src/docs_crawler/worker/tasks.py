"""The crawl task: one message on the queue is one URL to crawl."""

from dataclasses import asdict
from functools import cache
from typing import TypeIs, get_args

from redis import Redis

from docs_crawler.config import get_settings
from docs_crawler.crawler.fetch import make_client
from docs_crawler.crawler.frontier import Frontier
from docs_crawler.crawler.pipeline import CrawlJob, PipelineDeps, RetryPolicy, crawl_page
from docs_crawler.crawler.ratelimit import RateLimiter
from docs_crawler.crawler.robots_cache import RobotsCache
from docs_crawler.crawler.sites import site_configs
from docs_crawler.db.session import create_db_engine, create_session_factory
from docs_crawler.processing.clean import Site
from docs_crawler.worker.app import app

TASK_NAME = "docs_crawler.crawl_page"


@app.task(name=TASK_NAME)
def crawl_page_task(
    crawl_id: int, site: str, url: str, depth: int, max_pages: int, attempt: int = 0
) -> str:
    """Crawl one URL; the arguments are a CrawlJob, flattened to JSON by `send_job`."""
    if not is_site(site):
        raise ValueError(f"unknown site {site!r} in a crawl job")
    job = CrawlJob(crawl_id, site, url, depth, max_pages, attempt)
    return str(crawl_page(job, worker_deps()).outcome)


def is_site(value: str) -> TypeIs[Site]:
    return value in get_args(Site)


def send_job(job: CrawlJob, delay_seconds: float = 0) -> None:
    """Put a job on the queue for any worker to take, after `delay_seconds`."""
    if delay_seconds > 0:
        crawl_page_task.apply_async(kwargs=asdict(job), countdown=delay_seconds)
    else:  # no countdown at all: a countdown of 0 would still mark it as a delayed job
        crawl_page_task.apply_async(kwargs=asdict(job))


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
    )
