"""Starting crawls and retrying dead letters through the API (rolled-back database)."""

from collections.abc import Iterator
from dataclasses import asdict, replace
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from redis import Redis
from sqlalchemy.orm import Session, sessionmaker

from docs_crawler.api.deps import get_model_job_deps, get_pipeline_deps
from docs_crawler.crawler.frontier import Frontier
from docs_crawler.crawler.pipeline import CrawlJob, PipelineDeps
from docs_crawler.crawler.ratelimit import RateLimiter
from docs_crawler.crawler.robots_cache import RobotsCache
from docs_crawler.crawler.sites import site_configs
from docs_crawler.db.models import Crawl, DeadLetter
from docs_crawler.db.repository import create_crawl, save_model_dead_letter
from docs_crawler.llm.jobs import ModelJob, ModelJobDeps
from docs_crawler.testsite.app import ServerSettings, create_app

pytestmark = pytest.mark.integration

BASE = "http://testserver"
UA = "DocsCrawler/1.0 (+https://github.com/RaefKrayem/docs-crawler)"


@pytest.fixture
def sent() -> list[CrawlJob]:
    return []


@pytest.fixture
def deps(session: Session, redis_client: Redis, sent: list[CrawlJob]) -> Iterator[PipelineDeps]:
    """The crawler's connections, on the test's transaction, with a recording queue."""
    with TestClient(create_app(ServerSettings(pages=10, latency_ms=0))) as testsite:
        limiter = RateLimiter(redis_client)
        yield PipelineDeps(
            session_factory=sessionmaker(
                bind=session.connection(), join_transaction_mode="create_savepoint"
            ),
            frontier=Frontier(redis_client),
            client=testsite,
            configs=site_configs(BASE, 1000.0),
            send=lambda job, delay: sent.append(job),
            robots=RobotsCache(redis_client, testsite, limiter),
            limiter=limiter,
            user_agent=UA,
        )
    redis_client.delete(f"robots:{BASE}", "ratelimit:testserver")


def with_deps(client: TestClient, deps: PipelineDeps) -> TestClient:
    app = cast(FastAPI, client.app)  # TestClient types its app as any ASGI app
    app.dependency_overrides[get_pipeline_deps] = lambda: deps
    app.dependency_overrides[get_model_job_deps] = lambda: ModelJobDeps(
        deps.session_factory, no_model_jobs
    )
    return client


def no_model_jobs(job: ModelJob, delay: float) -> None:
    raise AssertionError(f"a crawl test sent a model job: {job}")


def forget_crawls(redis_client: Redis, *crawl_ids: int) -> None:
    for crawl_id in crawl_ids:
        redis_client.delete(f"crawl:{crawl_id}:seen", f"crawl:{crawl_id}:done")


# --- who may do it ---


@pytest.mark.parametrize(
    ("method", "path"),
    [("post", "/api/crawls"), ("get", "/api/dlq"), ("post", "/api/dlq/1/retry")],
)
def test_a_viewer_may_not_start_crawls_or_touch_dead_letters(
    viewer: TestClient, deps: PipelineDeps, method: str, path: str
) -> None:
    answer = getattr(with_deps(viewer, deps), method)(
        path, **({"json": {"site": "testsite"}} if method == "post" else {})
    )
    assert answer.status_code == 403


def test_without_a_login_nothing_can_be_started(viewer: TestClient, deps: PipelineDeps) -> None:
    viewer.cookies.clear()
    assert with_deps(viewer, deps).post("/api/crawls", json={"site": "testsite"}).status_code == 401


# --- starting crawls ---


def test_an_admin_starts_a_crawl_and_its_seed_is_queued(
    admin: TestClient, deps: PipelineDeps, sent: list[CrawlJob], redis_client: Redis
) -> None:
    answer = with_deps(admin, deps).post(
        "/api/crawls", json={"site": "testsite", "mode": "incremental", "max_pages": 5}
    )

    assert answer.status_code == 201
    crawl = answer.json()
    forget_crawls(redis_client, crawl["id"])
    assert (crawl["site"], crawl["mode"], crawl["status"], crawl["max_pages"]) == (
        "testsite",
        "incremental",
        "running",
        5,
    )
    assert [(job.url, job.mode, job.max_pages) for job in sent] == [
        (f"{BASE}/docs/1", "incremental", 5)
    ]


def test_a_page_cap_above_the_sites_is_refused(admin: TestClient, deps: PipelineDeps) -> None:
    answer = with_deps(admin, deps).post(
        "/api/crawls", json={"site": "testsite", "max_pages": 5000}
    )
    assert answer.status_code == 422


def test_a_site_that_cannot_be_crawled_now_is_a_conflict(
    admin: TestClient, deps: PipelineDeps
) -> None:
    answer = with_deps(admin, deps).post("/api/crawls", json={"site": "devdocs"})  # no browser here
    assert answer.status_code == 409
    assert "BROWSER_URL" in answer.json()["detail"]


def test_a_resent_request_with_the_same_idempotency_key_starts_one_crawl(
    admin: TestClient, deps: PipelineDeps, sent: list[CrawlJob], redis_client: Redis
) -> None:
    client = with_deps(admin, deps)
    request = {"site": "testsite", "max_pages": 5}
    key = {"Idempotency-Key": "start-testsite-1"}

    first = client.post("/api/crawls", json=request, headers=key)
    again = client.post("/api/crawls", json=request, headers=key)

    forget_crawls(redis_client, first.json()["id"])
    assert (first.status_code, again.status_code) == (201, 201)
    assert again.json() == first.json()
    assert "Idempotent-Replayed" not in first.headers
    assert again.headers["Idempotent-Replayed"] == "true"
    assert len(sent) == 1  # the seed was queued once


def test_an_idempotency_key_reused_for_another_crawl_is_refused(
    admin: TestClient, deps: PipelineDeps, sent: list[CrawlJob], redis_client: Redis
) -> None:
    client = with_deps(admin, deps)
    key = {"Idempotency-Key": "start-testsite-2"}
    first = client.post("/api/crawls", json={"site": "testsite", "max_pages": 5}, headers=key)

    other = client.post("/api/crawls", json={"site": "testsite", "max_pages": 6}, headers=key)

    forget_crawls(redis_client, first.json()["id"])
    assert other.status_code == 422
    assert "Idempotency-Key" in other.json()["detail"]
    assert len(sent) == 1


def test_requests_without_an_idempotency_key_each_start_a_crawl(
    admin: TestClient, deps: PipelineDeps, redis_client: Redis
) -> None:
    client = with_deps(admin, deps)
    request = {"site": "testsite", "max_pages": 5}

    ids = [client.post("/api/crawls", json=request).json()["id"] for _ in range(2)]

    forget_crawls(redis_client, *ids)
    assert ids[0] != ids[1]


# --- dead letters ---


def dead_letter(session: Session, url: str = f"{BASE}/flaky/x") -> tuple[int, int]:
    crawl_id = create_crawl(session, site="testsite", mode="full", max_pages=10, seeds=[url])
    letter = DeadLetter(
        crawl_id=crawl_id,
        url=url,
        last_error="HTTP 503",
        attempts=4,
        payload={"crawl_id": crawl_id, "site": "testsite", "url": url, "depth": 0, "max_pages": 10},
    )
    session.add(letter)
    crawl = session.get_one(Crawl, crawl_id)
    crawl.status, crawl.pages_queued, crawl.pages_failed = "finished", 1, 1
    session.flush()
    return crawl_id, letter.id


def test_an_admin_sees_dead_letters_filtered(
    admin: TestClient, deps: PipelineDeps, session: Session
) -> None:
    crawl_id, letter_id = dead_letter(session)

    listed = with_deps(admin, deps).get("/api/dlq", params={"crawl_id": crawl_id}).json()
    not_retried = with_deps(admin, deps).get(
        "/api/dlq", params={"crawl_id": crawl_id, "retried": False}
    )
    retried = with_deps(admin, deps).get("/api/dlq", params={"crawl_id": crawl_id, "retried": True})

    assert [(item["id"], item["last_error"], item["attempts"]) for item in listed] == [
        (letter_id, "HTTP 503", 4)
    ]
    assert len(not_retried.json()) == 1
    assert retried.json() == []


def test_retrying_reopens_the_crawl_and_queues_the_url_once(
    admin: TestClient,
    deps: PipelineDeps,
    session: Session,
    sent: list[CrawlJob],
    redis_client: Redis,
) -> None:
    crawl_id, letter_id = dead_letter(session)
    deps.frontier.claim(crawl_id, f"{BASE}/flaky/x", 10)
    deps.frontier.mark_done(crawl_id, f"{BASE}/flaky/x")
    client = with_deps(admin, deps)

    first = client.post(f"/api/dlq/{letter_id}/retry")
    again = client.post(f"/api/dlq/{letter_id}/retry")

    forget_crawls(redis_client, crawl_id)
    assert (first.status_code, first.json()["url"]) == (202, f"{BASE}/flaky/x")
    assert again.status_code == 409
    assert [job.url for job in sent] == [f"{BASE}/flaky/x"]
    session.expire_all()
    crawl = session.get_one(Crawl, crawl_id)
    assert (crawl.status, crawl.pages_failed) == ("running", 0)


def test_retrying_a_dead_letter_that_does_not_exist_is_404(
    admin: TestClient, deps: PipelineDeps
) -> None:
    assert with_deps(admin, deps).post("/api/dlq/-1/retry").status_code == 404


# --- model jobs share the dead-letter queue ---


def test_a_model_job_is_listed_and_sent_back_to_its_own_queue(
    admin: TestClient, deps: PipelineDeps, session: Session, sent: list[CrawlJob]
) -> None:
    job = ModelJob(
        task="docs_crawler.index_document",
        kind="index",
        key="document:api-test",
        url=f"{BASE}/page/1",
        args={"document_id": "api-test"},
        attempt=3,
    )
    save_model_dead_letter(
        session,
        kind="index",
        job_key=job.key,
        url=job.url,
        error="HTTP 503",
        attempts=4,
        payload=asdict(job),
    )
    model_sent: list[tuple[ModelJob, float]] = []
    model_deps = ModelJobDeps(deps.session_factory, lambda j, delay: model_sent.append((j, delay)))
    client = with_deps(admin, deps)
    cast(FastAPI, client.app).dependency_overrides[get_model_job_deps] = lambda: model_deps

    [listed] = [d for d in client.get("/api/dlq").json() if d["job_key"] == job.key]
    retried = client.post(f"/api/dlq/{listed['id']}/retry")

    assert (listed["kind"], listed["crawl_id"], listed["url"]) == ("index", None, job.url)
    assert (retried.status_code, retried.json()["kind"], retried.json()["crawl_id"]) == (
        202,
        "index",
        None,
    )
    assert model_sent == [(replace(job, attempt=0), 0)]
    assert sent == []  # nothing went to the crawl workers
