"""Crawl the testsite end to end, in one process, with the real Postgres and Redis.

A list stands in for RabbitMQ and the test plays one worker that takes jobs from it.
Everything written to Postgres is rolled back and every Redis key deleted afterwards.
"""

from collections import Counter, deque
from collections.abc import Iterator
from dataclasses import dataclass, field, replace

import httpx2
import pytest
from fastapi.testclient import TestClient
from redis import Redis
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from docs_crawler.crawler.fetch import make_client
from docs_crawler.crawler.frontier import Frontier
from docs_crawler.crawler.pipeline import CrawlJob, Outcome, PipelineDeps, crawl_page, start_crawl
from docs_crawler.crawler.sites import site_configs
from docs_crawler.db.models import (
    Base,
    Crawl,
    DeadLetter,
    Document,
    DocumentEvent,
    Fetch,
    Link,
    RejectedDocument,
)
from docs_crawler.testsite.app import ServerSettings, create_app

pytestmark = pytest.mark.integration

PAGES = 30
ALL_PAGES = PAGES + 1  # page 1 also links to /docs/hidden/1 (robots.txt is list 2's job)
BASE = "http://testserver"  # where TestClient serves the testsite
UA = "DocsCrawler/1.0 (+https://github.com/RaefKrayem/docs-crawler)"


class CrashError(Exception):
    """A worker dying in the middle of a job."""


@dataclass
class Crawler:
    """One worker and its queue; `run` takes jobs until the queue is empty."""

    deps: PipelineDeps
    queue: deque[CrawlJob]
    crawl_ids: list[int] = field(default_factory=list)
    outcomes: Counter[Outcome] = field(default_factory=Counter)

    def start(self, max_pages: int = 1000, seed: str = f"{BASE}/docs/1") -> int:
        config = replace(self.deps.configs["testsite"], seeds=(seed,))
        crawl_id = start_crawl(self.deps, config, max_pages)
        self.crawl_ids.append(crawl_id)
        return crawl_id

    def run(self, *, deliver_twice: bool = False) -> list[CrawlJob]:
        done: list[CrawlJob] = []
        while self.queue:
            job = self.queue.popleft()
            try:
                self.outcomes[crawl_page(job, self.deps).outcome] += 1
            except CrashError:
                self.queue.append(job)  # acks_late: RabbitMQ delivers the job again
                continue
            done.append(job)
            if deliver_twice:
                self.outcomes[crawl_page(job, self.deps).outcome] += 1
        return done

    def query(self, model: type[Base], crawl_id: int) -> int:
        """Rows of `model` that belong to `crawl_id`."""
        crawl_pages = select(Fetch.page_id).where(Fetch.crawl_id == crawl_id)
        conditions = {
            Fetch: Fetch.crawl_id == crawl_id,
            DeadLetter: DeadLetter.crawl_id == crawl_id,
            RejectedDocument: RejectedDocument.crawl_id == crawl_id,
            Document: Document.page_id.in_(crawl_pages),
            DocumentEvent: DocumentEvent.document_id.in_(
                select(Document.id).where(Document.page_id.in_(crawl_pages))
            ),
            Link: Link.document_id.in_(
                select(Document.id).where(Document.page_id.in_(crawl_pages))
            ),
        }
        query = select(func.count()).select_from(model).where(conditions[model])
        with self.deps.session_factory() as session:
            return session.execute(query).scalar_one()

    def crawl(self, crawl_id: int) -> Crawl:
        with self.deps.session_factory() as session:
            return session.get_one(Crawl, crawl_id)


@pytest.fixture
def session_factory(engine: Engine) -> Iterator[sessionmaker[Session]]:
    """Sessions whose commits only end savepoints; the outer rollback removes all."""
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            yield sessionmaker(bind=connection, join_transaction_mode="create_savepoint")
        finally:
            transaction.rollback()


@pytest.fixture
def testsite() -> Iterator[TestClient]:
    with TestClient(create_app(ServerSettings(pages=PAGES, latency_ms=0))) as client:
        yield client


def make_crawler(
    session_factory: sessionmaker[Session], frontier: Frontier, client: httpx2.Client
) -> Crawler:
    queue: deque[CrawlJob] = deque()
    deps = PipelineDeps(session_factory, frontier, client, site_configs(BASE, 1000.0), queue.append)
    return Crawler(deps, queue)


@pytest.fixture
def crawler(
    session_factory: sessionmaker[Session],
    frontier: Frontier,
    testsite: TestClient,
    redis_client: Redis,
) -> Iterator[Crawler]:
    crawler = make_crawler(session_factory, frontier, testsite)
    yield crawler
    delete_redis_keys(redis_client, crawler)


def delete_redis_keys(redis_client: Redis, crawler: Crawler) -> None:
    for crawl_id in crawler.crawl_ids:
        redis_client.delete(f"crawl:{crawl_id}:seen", f"crawl:{crawl_id}:done")


def assert_finished(
    crawler: Crawler, crawl_id: int, queued: int, fetched: int, failed: int
) -> None:
    crawl = crawler.crawl(crawl_id)
    assert crawl.status == "finished"
    assert crawl.finished_at is not None
    assert (crawl.pages_queued, crawl.pages_fetched, crawl.pages_failed) == (
        queued,
        fetched,
        failed,
    )
    assert crawler.deps.frontier.counts(crawl_id).remaining == 0


# --- a normal crawl ---


def test_a_crawl_saves_every_page_once_and_finishes(crawler: Crawler) -> None:
    crawl_id = crawler.start()
    crawler.run()

    assert crawler.query(Fetch, crawl_id) == ALL_PAGES
    assert crawler.query(Document, crawl_id) == ALL_PAGES
    assert crawler.query(DocumentEvent, crawl_id) == ALL_PAGES
    assert crawler.query(Link, crawl_id) > ALL_PAGES  # next, prev and "see also"
    assert crawler.outcomes == Counter({Outcome.SAVED: ALL_PAGES})
    assert_finished(crawler, crawl_id, queued=ALL_PAGES, fetched=ALL_PAGES, failed=0)


def test_the_page_cap_stops_the_crawl_which_still_finishes(crawler: Crawler) -> None:
    crawl_id = crawler.start(max_pages=10)
    crawler.run()

    assert crawler.query(Fetch, crawl_id) == 10
    assert_finished(crawler, crawl_id, queued=10, fetched=10, failed=0)


def test_a_second_crawl_finds_the_documents_already_stored(crawler: Crawler) -> None:
    crawler.start(max_pages=5)
    crawler.run()
    crawler.outcomes.clear()

    second = crawler.start(max_pages=5)
    crawler.run()

    assert crawler.query(Fetch, second) == 5  # every crawl keeps its own raw answers
    assert crawler.outcomes == Counter({Outcome.KNOWN: 5})  # but no document twice


# --- jobs that run more than once ---


def test_every_job_delivered_twice_changes_nothing(crawler: Crawler) -> None:
    crawl_id = crawler.start()
    crawler.run(deliver_twice=True)

    assert crawler.query(Fetch, crawl_id) == ALL_PAGES
    assert crawler.query(Document, crawl_id) == ALL_PAGES
    assert crawler.query(DocumentEvent, crawl_id) == ALL_PAGES
    assert crawler.outcomes[Outcome.DUPLICATE] == ALL_PAGES
    assert_finished(crawler, crawl_id, queued=ALL_PAGES, fetched=ALL_PAGES, failed=0)


def test_jobs_replayed_after_the_crawl_finished_change_nothing(crawler: Crawler) -> None:
    crawl_id = crawler.start()
    jobs = crawler.run()
    links = crawler.query(Link, crawl_id)

    crawler.queue.extend(jobs)  # e.g. a broker that re-delivers everything
    crawler.run()

    assert crawler.query(Fetch, crawl_id) == ALL_PAGES
    assert crawler.query(Link, crawl_id) == links
    assert_finished(crawler, crawl_id, queued=ALL_PAGES, fetched=ALL_PAGES, failed=0)


def test_a_crash_after_saving_a_page_loses_none_of_its_links(crawler: Crawler) -> None:
    send = crawler.deps.send
    calls = 0

    def send_then_crash(job: CrawlJob) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:  # page 1 has saved and queued one link, then its worker dies
            raise CrashError
        send(job)

    crawler.deps = replace(crawler.deps, send=send_then_crash)
    crawl_id = crawler.start()
    crawler.run()

    assert crawler.outcomes[Outcome.RERUN] == 1  # the re-delivered job used the saved HTML
    assert crawler.query(Fetch, crawl_id) == ALL_PAGES
    assert crawler.query(Document, crawl_id) == ALL_PAGES
    assert_finished(crawler, crawl_id, queued=ALL_PAGES, fetched=ALL_PAGES, failed=0)


def test_a_crash_between_done_and_finished_is_repaired_by_the_copy(
    crawler: Crawler, session_factory: sessionmaker[Session]
) -> None:
    crawl_id = crawler.start(max_pages=1)
    [job] = crawler.run()
    with session_factory.begin() as session:  # undo "finished" as if the worker died first
        crawl = session.get_one(Crawl, crawl_id)
        crawl.status, crawl.finished_at = "running", None

    crawler.queue.append(job)
    crawler.run()

    assert crawler.outcomes[Outcome.DUPLICATE] == 1
    assert_finished(crawler, crawl_id, queued=1, fetched=1, failed=0)


# --- pages that do not become documents ---


def test_an_error_answer_is_stored_and_counted_as_failed(crawler: Crawler) -> None:
    crawl_id = crawler.start(seed=f"{BASE}/docs/{PAGES + 1}")  # past the last page: 404
    crawler.run()

    assert crawler.outcomes == Counter({Outcome.HTTP_ERROR: 1})
    assert crawler.query(Fetch, crawl_id) == 1
    assert crawler.query(Document, crawl_id) == 0
    assert_finished(crawler, crawl_id, queued=1, fetched=0, failed=1)


def test_a_page_without_content_is_rejected_with_its_reason(
    session_factory: sessionmaker[Session], frontier: Frontier, redis_client: Redis
) -> None:
    def no_article(request: httpx2.Request) -> httpx2.Response:
        html = "<html><head><title>x</title></head><body><nav>menu</nav></body></html>"
        return httpx2.Response(200, headers={"Content-Type": "text/html"}, text=html)

    crawler = make_crawler(
        session_factory, frontier, make_client(UA, httpx2.MockTransport(no_article))
    )
    try:
        crawl_id = crawler.start()
        crawler.run()

        assert crawler.outcomes == Counter({Outcome.REJECTED: 1})
        with session_factory() as session:
            reason = session.execute(
                select(RejectedDocument.reason).where(RejectedDocument.crawl_id == crawl_id)
            ).scalar_one()
        assert "No content area" in reason
        assert_finished(crawler, crawl_id, queued=1, fetched=1, failed=0)
    finally:
        delete_redis_keys(redis_client, crawler)


def test_a_fetch_without_an_answer_becomes_a_dead_letter(
    session_factory: sessionmaker[Session], frontier: Frontier, redis_client: Redis
) -> None:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused")

    crawler = make_crawler(session_factory, frontier, make_client(UA, httpx2.MockTransport(refuse)))
    try:
        crawl_id = crawler.start()
        crawler.run(deliver_twice=True)

        assert crawler.outcomes == Counter({Outcome.FETCH_FAILED: 1, Outcome.DUPLICATE: 1})
        with session_factory() as session:
            letter = session.execute(
                select(DeadLetter).where(DeadLetter.crawl_id == crawl_id)
            ).scalar_one()
        assert letter.attempts == 1
        assert letter.last_error.startswith("ConnectionError")
        assert letter.payload["url"] == f"{BASE}/docs/1"
        assert_finished(crawler, crawl_id, queued=1, fetched=0, failed=1)
    finally:
        delete_redis_keys(redis_client, crawler)


# --- starting a crawl ---


def test_starting_a_crawl_queues_its_seed_and_counts_it(crawler: Crawler) -> None:
    crawl_id = crawler.start(max_pages=5)

    assert [job.url for job in crawler.queue] == [f"{BASE}/docs/1"]
    assert (crawler.queue[0].depth, crawler.queue[0].max_pages) == (0, 5)
    crawl = crawler.crawl(crawl_id)
    assert (crawl.status, crawl.pages_queued) == ("running", 1)


def test_a_crawl_whose_seeds_cannot_be_queued_is_marked_failed(
    crawler: Crawler, session_factory: sessionmaker[Session]
) -> None:
    def broker_down(job: CrawlJob) -> None:
        raise ConnectionRefusedError("RabbitMQ is not running")

    crawler.deps = replace(crawler.deps, send=broker_down)
    with pytest.raises(ConnectionRefusedError):
        crawler.start()

    with session_factory() as session:
        crawl = session.execute(select(Crawl).order_by(Crawl.id.desc()).limit(1)).scalar_one()
    crawler.crawl_ids.append(crawl.id)  # so its Redis keys are deleted
    assert crawl.status == "failed"
    assert crawl.finished_at is not None
