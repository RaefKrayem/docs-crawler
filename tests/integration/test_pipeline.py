"""Crawl the testsite end to end, in one process, with the real Postgres and Redis.

A list stands in for RabbitMQ and the test plays one worker that takes jobs from it.
Everything written to Postgres is rolled back and every Redis key deleted afterwards.
"""

import time
import uuid
from collections import Counter, deque
from collections.abc import Iterator
from dataclasses import dataclass, field, replace

import httpx2
import pytest
from fastapi.testclient import TestClient
from redis import Redis
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from docs_crawler.crawler.fetch import FetchResult, fetch, make_client
from docs_crawler.crawler.frontier import Frontier
from docs_crawler.crawler.pipeline import (
    BrowserNotConfiguredError,
    CrawlJob,
    DeadLetterRetryError,
    Outcome,
    PipelineDeps,
    RetryPolicy,
    SeedBlockedError,
    crawl_page,
    retry_dead_letter,
    start_crawl,
)
from docs_crawler.crawler.ratelimit import RateLimiter
from docs_crawler.crawler.robots_cache import RobotsCache
from docs_crawler.crawler.sites import site_configs
from docs_crawler.db.models import (
    Base,
    Crawl,
    CrawlMode,
    DeadLetter,
    Document,
    DocumentEvent,
    Fetch,
    Link,
    Page,
    RejectedDocument,
)
from docs_crawler.processing.clean import Site
from docs_crawler.testsite.app import ServerSettings, create_app

pytestmark = pytest.mark.integration

PAGES = 30
# Page 1 also links to the two editable pages, and to /docs/hidden/1, which robots.txt
# keeps out.
ALL_PAGES = PAGES + 2
BASE = "http://testserver"  # where TestClient serves the testsite
HIDDEN = f"{BASE}/docs/hidden/1"
UA = "DocsCrawler/1.0 (+https://github.com/RaefKrayem/docs-crawler)"
FAST = 1000.0  # requests per second: the rate limit never makes a normal test wait


class CrashError(Exception):
    """A worker dying in the middle of a job."""


@dataclass
class Crawler:
    """One worker and its queue; `run` takes jobs until the queue is empty."""

    deps: PipelineDeps
    queue: deque[tuple[CrawlJob, float]]  # each job with the delay it was sent with
    crawl_ids: list[int] = field(default_factory=list)
    outcomes: Counter[Outcome] = field(default_factory=Counter)
    delays: list[float] = field(default_factory=list)  # every delay > 0 jobs were sent with

    def send(self, job: CrawlJob, delay: float) -> None:
        if delay > 0:
            self.delays.append(delay)
        self.queue.append((job, delay))

    def jobs(self) -> list[CrawlJob]:
        return [job for job, _ in self.queue]

    def start(
        self, max_pages: int = 1000, seed: str = f"{BASE}/docs/1", mode: CrawlMode = "full"
    ) -> int:
        config = replace(self.deps.configs["testsite"], seeds=(seed,))
        crawl_id = start_crawl(self.deps, config, max_pages, mode)
        self.crawl_ids.append(crawl_id)
        return crawl_id

    def run(self, *, deliver_twice: bool = False, sleep: bool = True) -> list[CrawlJob]:
        """Run jobs until none is left; `sleep=False` skips waits (they are in `delays`)."""
        done: list[CrawlJob] = []
        while self.queue:
            job, delay = self.queue.popleft()
            if sleep:
                time.sleep(delay)  # like a Celery countdown
            try:
                self.outcomes[crawl_page(job, self.deps).outcome] += 1
            except CrashError:
                self.queue.append((job, 0))  # acks_late: RabbitMQ delivers the job again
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
    session_factory: sessionmaker[Session],
    redis_client: Redis,
    client: httpx2.Client,
    rate: float = FAST,
) -> Crawler:
    limiter = RateLimiter(redis_client)
    crawler = Crawler(
        deps=PipelineDeps(
            session_factory=session_factory,
            frontier=Frontier(redis_client),
            client=client,
            configs=site_configs(BASE, rate),
            send=lambda job, delay: None,  # replaced below, once the crawler exists
            robots=RobotsCache(redis_client, client, limiter),
            limiter=limiter,
            user_agent=UA,
        ),
        queue=deque(),
    )
    crawler.deps = replace(crawler.deps, send=crawler.send)
    return crawler


@pytest.fixture
def crawler(
    session_factory: sessionmaker[Session], testsite: TestClient, redis_client: Redis
) -> Iterator[Crawler]:
    crawler = make_crawler(session_factory, redis_client, testsite)
    yield crawler
    delete_redis_keys(redis_client, crawler)


def delete_redis_keys(redis_client: Redis, crawler: Crawler) -> None:
    for crawl_id in crawler.crawl_ids:
        redis_client.delete(f"crawl:{crawl_id}:seen", f"crawl:{crawl_id}:done")
    # Every test site here is "testserver": a cached robots.txt must not leak into the
    # next test, which may serve a different one.
    redis_client.delete(f"robots:{BASE}", "ratelimit:testserver")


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
    assert crawler.outcomes == Counter({Outcome.UNCHANGED: 5})  # but no document twice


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

    crawler.queue.extend((job, 0) for job in jobs)  # a broker that re-delivers everything
    crawler.run()

    assert crawler.query(Fetch, crawl_id) == ALL_PAGES
    assert crawler.query(Link, crawl_id) == links
    assert_finished(crawler, crawl_id, queued=ALL_PAGES, fetched=ALL_PAGES, failed=0)


def test_a_crash_after_saving_a_page_loses_none_of_its_links(crawler: Crawler) -> None:
    send = crawler.deps.send
    calls = 0

    def send_then_crash(job: CrawlJob, delay: float) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:  # page 1 has saved and queued one link, then its worker dies
            raise CrashError
        send(job, delay)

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

    crawler.queue.append((job, 0))
    crawler.run()

    assert crawler.outcomes[Outcome.DUPLICATE] == 1
    assert_finished(crawler, crawl_id, queued=1, fetched=1, failed=0)


# --- pages that do not become documents ---


def test_a_missing_page_is_stored_and_marked_removed(crawler: Crawler) -> None:
    crawl_id = crawler.start(seed=f"{BASE}/docs/{PAGES + 1}")  # past the last page: 404
    crawler.run()

    assert crawler.outcomes == Counter({Outcome.REMOVED: 1})
    assert crawler.query(Fetch, crawl_id) == 1
    assert crawler.query(Document, crawl_id) == 0
    assert removed_pages(crawler) == {f"/docs/{PAGES + 1}"}
    assert_finished(crawler, crawl_id, queued=1, fetched=1, failed=0)  # an answer, not a failure


def test_a_page_without_content_is_rejected_with_its_reason(
    session_factory: sessionmaker[Session], redis_client: Redis
) -> None:
    def no_article(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/robots.txt":
            return httpx2.Response(404)
        html = "<html><head><title>x</title></head><body><nav>menu</nav></body></html>"
        return httpx2.Response(200, headers={"Content-Type": "text/html"}, text=html)

    client = make_client(UA, httpx2.MockTransport(no_article))
    crawler = make_crawler(session_factory, redis_client, client)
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


# --- starting a crawl ---


def test_starting_a_crawl_queues_its_seed_and_counts_it(crawler: Crawler) -> None:
    crawl_id = crawler.start(max_pages=5)

    [seed] = crawler.jobs()
    assert (seed.url, seed.depth, seed.max_pages) == (f"{BASE}/docs/1", 0, 5)
    crawl = crawler.crawl(crawl_id)
    assert (crawl.status, crawl.pages_queued) == ("running", 1)


def test_a_crawl_whose_seeds_cannot_be_queued_is_marked_failed(
    crawler: Crawler, session_factory: sessionmaker[Session]
) -> None:
    def broker_down(job: CrawlJob, delay: float) -> None:
        raise ConnectionRefusedError("RabbitMQ is not running")

    crawler.deps = replace(crawler.deps, send=broker_down)
    with pytest.raises(ConnectionRefusedError):
        crawler.start()

    with session_factory() as session:
        crawl = session.execute(select(Crawl).order_by(Crawl.id.desc()).limit(1)).scalar_one()
    crawler.crawl_ids.append(crawl.id)  # so its Redis keys are deleted
    assert crawl.status == "failed"
    assert crawl.finished_at is not None


# --- robots.txt and the rate limit ---


def test_a_page_robots_txt_disallows_is_never_fetched(crawler: Crawler) -> None:
    crawl_id = crawler.start()
    crawler.run()

    with crawler.deps.session_factory() as session:
        hidden = session.execute(
            select(func.count()).select_from(Fetch).where(Fetch.final_url == HIDDEN)
        ).scalar_one()
    assert hidden == 0
    assert not crawler.deps.frontier.is_done(crawl_id, HIDDEN)  # never even queued
    assert_finished(crawler, crawl_id, queued=ALL_PAGES, fetched=ALL_PAGES, failed=0)


def test_a_seed_robots_txt_disallows_starts_no_crawl(
    crawler: Crawler, session_factory: sessionmaker[Session]
) -> None:
    def crawls() -> int:
        with session_factory() as session:
            return session.execute(select(func.count()).select_from(Crawl)).scalar_one()

    before = crawls()
    with pytest.raises(SeedBlockedError, match="docs/hidden/1"):
        crawler.start(seed=HIDDEN)
    assert crawls() == before
    assert crawler.jobs() == []


def test_a_slow_site_sends_jobs_back_to_wait_instead_of_rushing(
    session_factory: sessionmaker[Session], testsite: TestClient, redis_client: Redis
) -> None:
    crawler = make_crawler(session_factory, redis_client, testsite, rate=0.5)  # 1 every 2 s
    try:
        crawl_id = crawler.start(max_pages=2)
        crawler.run()

        assert crawler.outcomes[Outcome.RATE_LIMITED] >= 1
        assert all(1 < delay <= 2 for delay in crawler.delays)
        with session_factory() as session:
            times = sorted(
                session.execute(
                    select(Fetch.fetched_at).where(Fetch.crawl_id == crawl_id)
                ).scalars()
            )
        assert (times[1] - times[0]).total_seconds() >= 1.9  # never faster than the rate
        assert_finished(crawler, crawl_id, queued=2, fetched=2, failed=0)
    finally:
        delete_redis_keys(redis_client, crawler)


# --- retries and dead letters ---


def dead_letter(session_factory: sessionmaker[Session], crawl_id: int) -> DeadLetter:
    with session_factory() as session:
        return session.execute(
            select(DeadLetter).where(DeadLetter.crawl_id == crawl_id)
        ).scalar_one()


def test_a_flaky_page_is_retried_and_saved_on_the_third_attempt(crawler: Crawler) -> None:
    crawl_id = crawler.start(seed=f"{BASE}/flaky/twice?fail=2")
    crawler.run(sleep=False)

    assert crawler.outcomes == Counter({Outcome.RETRY: 2, Outcome.SAVED: 1})
    first, second = crawler.delays
    assert 0 <= first <= 2  # each window doubles: up to 2 s, then up to 4 s
    assert 0 <= second <= 4
    assert crawler.query(Fetch, crawl_id) == 1  # only the answer that worked is kept
    assert_finished(crawler, crawl_id, queued=1, fetched=1, failed=0)


def test_a_retry_never_comes_sooner_than_retry_after(crawler: Crawler) -> None:
    crawl_id = crawler.start(seed=f"{BASE}/flaky/slow-down?fail=2&retry_after=5&status=429")
    crawler.run(sleep=False)

    assert crawler.outcomes == Counter({Outcome.RETRY: 2, Outcome.SAVED: 1})
    assert len(crawler.delays) == 2
    assert all(delay >= 5 for delay in crawler.delays)
    assert_finished(crawler, crawl_id, queued=1, fetched=1, failed=0)


def test_a_url_that_always_fails_ends_as_one_dead_letter(
    crawler: Crawler, session_factory: sessionmaker[Session]
) -> None:
    crawl_id = crawler.start(seed=f"{BASE}/status/503")
    [last_job] = crawler.run(sleep=False)[-1:]

    assert crawler.outcomes == Counter({Outcome.RETRY: 3, Outcome.DEAD_LETTER: 1})
    letter = dead_letter(session_factory, crawl_id)
    assert (letter.attempts, letter.last_error) == (4, "HTTP 503")
    assert letter.payload["attempt"] == 0  # an admin retry starts with fresh attempts
    assert crawler.query(Fetch, crawl_id) == 0
    assert_finished(crawler, crawl_id, queued=1, fetched=0, failed=1)

    crawler.queue.append((last_job, 0))  # the broker delivers the last attempt again
    crawler.run(sleep=False)
    assert crawler.outcomes[Outcome.DUPLICATE] == 1
    assert_finished(crawler, crawl_id, queued=1, fetched=0, failed=1)  # counted once


def test_a_site_asking_to_wait_too_long_is_dead_lettered_at_once(
    crawler: Crawler, session_factory: sessionmaker[Session]
) -> None:
    crawl_id = crawler.start(seed=f"{BASE}/status/429?retry_after=3600")
    crawler.run(sleep=False)

    assert crawler.outcomes == Counter({Outcome.DEAD_LETTER: 1})
    letter = dead_letter(session_factory, crawl_id)
    assert letter.attempts == 1
    assert "Retry-After 3600 s is over 600 s" in letter.last_error


@pytest.mark.parametrize(
    ("error", "outcomes", "attempts"),
    [
        pytest.param(
            httpx2.ConnectError("connection refused"),
            Counter({Outcome.RETRY: 3, Outcome.DEAD_LETTER: 1}),
            4,
            id="refused-is-retried",
        ),
        pytest.param(
            httpx2.UnsupportedProtocol("ftp"),
            Counter({Outcome.DEAD_LETTER: 1}),
            1,
            id="permanent-error-is-not",
        ),
    ],
)
def test_a_fetch_without_an_answer(
    session_factory: sessionmaker[Session],
    redis_client: Redis,
    error: Exception,
    outcomes: Counter[Outcome],
    attempts: int,
) -> None:
    def fail(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/robots.txt":
            return httpx2.Response(404)
        raise error

    client = make_client(UA, httpx2.MockTransport(fail))
    crawler = make_crawler(session_factory, redis_client, client)
    try:
        crawl_id = crawler.start()
        crawler.run(sleep=False)

        assert crawler.outcomes == outcomes
        letter = dead_letter(session_factory, crawl_id)
        assert letter.attempts == attempts
        assert letter.last_error.startswith(type(error).__name__ if attempts == 1 else "Conn")
        assert letter.payload["url"] == f"{BASE}/docs/1"
        assert_finished(crawler, crawl_id, queued=1, fetched=0, failed=1)
    finally:
        delete_redis_keys(redis_client, crawler)


def test_the_number_of_attempts_comes_from_the_policy(crawler: Crawler) -> None:
    crawler.deps = replace(crawler.deps, retry=RetryPolicy(max_attempts=2))
    crawler.start(seed=f"{BASE}/status/503")
    crawler.run(sleep=False)
    assert crawler.outcomes == Counter({Outcome.RETRY: 1, Outcome.DEAD_LETTER: 1})


# --- an admin sends a dead letter back ---


def test_an_admin_retry_gives_a_dead_letter_fresh_attempts(
    crawler: Crawler, session_factory: sessionmaker[Session]
) -> None:
    # 9 failures: attempts 1-4 fail, after a retry 5-8 fail, after a second retry 9
    # fails and 10 works.
    crawl_id = crawler.start(seed=f"{BASE}/flaky/stubborn?fail=9")
    crawler.run(sleep=False)
    letter_id = dead_letter(session_factory, crawl_id).id
    assert_finished(crawler, crawl_id, queued=1, fetched=0, failed=1)

    retry_dead_letter(crawler.deps, letter_id)
    crawl = crawler.crawl(crawl_id)
    assert (crawl.status, crawl.finished_at, crawl.pages_failed) == ("running", None, 0)
    with pytest.raises(DeadLetterRetryError, match="already sent back"):
        retry_dead_letter(crawler.deps, letter_id)  # one retry at a time

    crawler.run(sleep=False)  # fails 4 more times: the same dead letter, counted again
    letter = dead_letter(session_factory, crawl_id)
    assert (letter.id, letter.attempts, letter.retried_at) == (letter_id, 8, None)
    assert_finished(crawler, crawl_id, queued=1, fetched=0, failed=1)

    retry_dead_letter(crawler.deps, letter_id)
    crawler.run(sleep=False)  # fails once more, then works

    assert crawler.query(Document, crawl_id) == 1
    assert dead_letter(session_factory, crawl_id).retried_at is not None
    assert_finished(crawler, crawl_id, queued=1, fetched=1, failed=0)


def test_retrying_a_dead_letter_that_does_not_exist_fails(crawler: Crawler) -> None:
    with pytest.raises(DeadLetterRetryError, match="no dead letter -1"):
        retry_dead_letter(crawler.deps, -1)


# --- versions, 304s and removed pages ---


def removed_pages(crawler: Crawler) -> set[str]:
    """Paths of the testsite pages marked removed."""
    with crawler.deps.session_factory() as session:
        urls = session.execute(
            select(Page.url).where(Page.url.startswith(BASE), Page.removed_at.is_not(None))
        ).scalars()
        return {url.removeprefix(BASE) for url in urls}


def versions(crawler: Crawler, path: str) -> list[tuple[int, str, str]]:
    """(version, content hash, outbox event) of every stored version of a page."""
    with crawler.deps.session_factory() as session:
        rows = session.execute(
            select(Document.version, Document.content_hash, DocumentEvent.event_type)
            .join(Page, Page.id == Document.page_id)
            .join(DocumentEvent, DocumentEvent.document_id == Document.id)
            .where(Page.url == f"{BASE}{path}")
            .order_by(Document.version)
        )
        return [(row.version, row.content_hash, row.event_type) for row in rows]


def test_an_incremental_crawl_downloads_nothing_unchanged_but_reaches_every_page(
    crawler: Crawler,
) -> None:
    crawler.start()
    crawler.run()
    crawler.outcomes.clear()

    crawl_id = crawler.start(mode="incremental")
    crawler.run()

    assert crawler.outcomes == Counter({Outcome.NOT_MODIFIED: ALL_PAGES})
    with crawler.deps.session_factory() as session:
        answers = session.execute(
            select(Fetch.status_code, Fetch.raw_html).where(Fetch.crawl_id == crawl_id)
        ).all()
    assert {tuple(answer) for answer in answers} == {(304, None)}
    assert_finished(crawler, crawl_id, queued=ALL_PAGES, fetched=ALL_PAGES, failed=0)


def test_a_changed_page_gets_a_new_version_and_the_old_one_is_kept(
    crawler: Crawler, testsite: TestClient
) -> None:
    crawler.start()
    crawler.run()
    testsite.put("/editable/intro", content="The intro was rewritten.")
    crawler.outcomes.clear()

    crawler.start(mode="incremental")
    crawler.run()

    assert crawler.outcomes == Counter({Outcome.CHANGED: 1, Outcome.NOT_MODIFIED: ALL_PAGES - 1})
    (v1, hash1, event1), (v2, hash2, event2) = versions(crawler, "/editable/intro")
    assert (v1, event1, v2, event2) == (1, "created", 2, "changed")
    assert hash1 != hash2


def send_versions_to(crawler: Crawler, sites: frozenset[Site]) -> list[tuple[uuid.UUID, str]]:
    """Make the crawler record the versions it sends to be indexed, instead of queueing."""
    sent: list[tuple[uuid.UUID, str]] = []
    crawler.deps = replace(
        crawler.deps,
        send_index=lambda document_id, url: sent.append((document_id, url)),
        index_sites=sites,
    )
    return sent


def newest_version_id(crawler: Crawler, path: str) -> uuid.UUID:
    with crawler.deps.session_factory() as session:
        return session.execute(
            select(Document.id)
            .join(Page, Page.id == Document.page_id)
            .where(Page.url == f"{BASE}{path}")
            .order_by(Document.version.desc())
            .limit(1)
        ).scalar_one()


def test_each_new_version_is_sent_to_be_indexed_once(
    crawler: Crawler, testsite: TestClient
) -> None:
    sent = send_versions_to(crawler, frozenset({"testsite"}))
    crawler.start()
    crawler.run(deliver_twice=True)  # a job run twice still sends its version once
    assert len(sent) == ALL_PAGES
    assert len(set(sent)) == ALL_PAGES

    testsite.put("/editable/intro", content="The intro was rewritten.")
    sent.clear()
    crawler.start(mode="incremental")
    crawler.run()

    # Only the changed page: unchanged pages (304) make no version and send nothing.
    path = "/editable/intro"
    assert sent == [(newest_version_id(crawler, path), f"{BASE}{path}")]


def test_a_site_not_chosen_for_indexing_sends_nothing(crawler: Crawler) -> None:
    sent = send_versions_to(crawler, frozenset({"python_docs", "devdocs", "mdn"}))
    crawler.start()
    crawler.run()

    assert crawler.outcomes == Counter({Outcome.SAVED: ALL_PAGES})
    assert sent == []


def test_a_full_crawl_of_unchanged_pages_stores_no_new_version(crawler: Crawler) -> None:
    crawler.start()
    crawler.run()
    crawler.outcomes.clear()

    crawler.start()  # full: every page is downloaded again
    crawler.run()

    assert crawler.outcomes == Counter({Outcome.UNCHANGED: ALL_PAGES})
    assert [version for version, _, _ in versions(crawler, "/editable/intro")] == [1]


def test_a_deleted_page_is_marked_removed_and_comes_back_when_put_back(
    crawler: Crawler, testsite: TestClient
) -> None:
    crawler.start()
    crawler.run()
    testsite.delete("/editable/changelog")

    crawler.start(mode="incremental")
    crawler.run()
    assert removed_pages(crawler) == {"/editable/changelog"}

    testsite.put("/editable/changelog", content="The changelog is back.")
    crawler.outcomes.clear()
    crawler.start(mode="incremental")
    crawler.run()

    assert removed_pages(crawler) == set()
    assert crawler.outcomes[Outcome.CHANGED] == 1  # back with new text: version 2


def test_a_full_crawl_marks_the_pages_it_no_longer_sees_removed(
    crawler: Crawler, session_factory: sessionmaker[Session], redis_client: Redis
) -> None:
    crawler.start()
    crawler.run()

    with TestClient(create_app(ServerSettings(pages=PAGES - 5, latency_ms=0))) as smaller:
        shrunk = make_crawler(session_factory, redis_client, smaller)
        try:
            shrunk.start(max_pages=10)  # capped: it may have missed pages, so nothing
            shrunk.run()
            shrunk.start(seed=f"{BASE}/docs/2")  # its own seed: it saw only a corner
            shrunk.run()
            assert removed_pages(crawler) == set()

            shrunk.start()  # full, from the site's seeds, not capped: it saw everything
            shrunk.run()
        finally:
            delete_redis_keys(redis_client, shrunk)

    assert removed_pages(crawler) == {f"/docs/{n}" for n in range(PAGES - 4, PAGES + 1)}


def test_a_crash_in_an_incremental_crawl_still_follows_the_stored_links(
    crawler: Crawler,
) -> None:
    crawler.start()
    crawler.run()
    send = crawler.deps.send
    calls = 0

    def send_then_crash(job: CrawlJob, delay: float) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:  # page 1 answered 304 and queued one link, then its worker dies
            raise CrashError
        send(job, delay)

    crawler.deps = replace(crawler.deps, send=send_then_crash)
    crawler.outcomes.clear()
    crawl_id = crawler.start(mode="incremental")
    crawler.run()

    assert crawler.outcomes[Outcome.RERUN] == 1  # the stored version's links, not the 304's
    assert_finished(crawler, crawl_id, queued=ALL_PAGES, fetched=ALL_PAGES, failed=0)


# --- the shared browser, only for sites that need it ---


class FakeBrowser:
    """Stands in for the browser container: "renders" pages with a plain HTTP client."""

    def __init__(self, client: httpx2.Client) -> None:
        self.client = client
        self.rendered: list[tuple[str, str]] = []

    def fetch(self, url: str, wait_for: str, not_found: str | None = None) -> FetchResult:
        self.rendered.append((url, wait_for))
        return fetch(self.client, url)


def as_browser_site(crawler: Crawler) -> None:
    config = replace(crawler.deps.configs["testsite"], render="browser", wait_for="main h1")
    crawler.deps = replace(crawler.deps, configs={"testsite": config})


def test_a_browser_site_is_always_rendered_in_the_browser(
    crawler: Crawler, testsite: TestClient
) -> None:
    browser = FakeBrowser(testsite)
    as_browser_site(crawler)
    crawler.deps = replace(crawler.deps, browser=browser)

    crawl_id = crawler.start(max_pages=10)
    crawler.run()

    assert len(browser.rendered) == 10
    assert {wait_for for _, wait_for in browser.rendered} == {"main h1"}
    assert_finished(crawler, crawl_id, queued=10, fetched=10, failed=0)


def test_an_http_site_never_uses_the_browser(crawler: Crawler, testsite: TestClient) -> None:
    browser = FakeBrowser(testsite)
    crawler.deps = replace(crawler.deps, browser=browser)

    crawler.start(max_pages=10)
    crawler.run()

    assert browser.rendered == []


def test_a_browser_site_cannot_start_without_the_browser(crawler: Crawler) -> None:
    as_browser_site(crawler)
    with pytest.raises(BrowserNotConfiguredError, match="BROWSER_URL"):
        crawler.start()
    assert crawler.jobs() == []
