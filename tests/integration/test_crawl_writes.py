"""The writes one crawled page makes: each must be safe to run twice."""

import uuid
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from docs_crawler.crawler.fetch import FetchResult
from docs_crawler.crawler.links import Link as FoundLink
from docs_crawler.db.models import Base, Crawl, DeadLetter, DocumentEvent, Fetch, Link
from docs_crawler.db.repository import (
    add_document_event,
    count_fetch,
    create_crawl,
    finish_crawl,
    get_fetch,
    record_queued,
    save_dead_letter,
    save_document,
    save_fetch,
    save_links,
    upsert_page,
)
from docs_crawler.processing.blocks import Block, ParagraphBlock
from docs_crawler.processing.hashing import content_hash
from docs_crawler.processing.schema import CleanDocument, document_id

pytestmark = pytest.mark.integration

FETCHED_AT = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def new_page(session: Session) -> tuple[int, str]:
    url = f"http://testsite:8000/docs/{uuid4().hex}"
    return upsert_page(session, site="testsite", url=url), url


def answer(url: str, status: int = 200) -> FetchResult:
    return FetchResult(
        url=url,
        final_url=url,
        status=status,
        html="<main id='content'><h1>t</h1></main>" if status == 200 else None,
        etag='"v1"',
        last_modified=None,
        retry_after=None,
        fetched_at=FETCHED_AT,
    )


def new_document(session: Session) -> uuid.UUID:
    page_id, url = new_page(session)
    blocks: list[Block] = [ParagraphBlock(heading_path=["t"], text="text")]
    document = CleanDocument(
        id=document_id(url, 1),
        url=url,
        site="testsite",
        title="t",
        blocks=blocks,
        content_hash=content_hash("t", blocks),
        crawled_at=FETCHED_AT,
        version=1,
        site_fields={},
    )
    save_document(session, page_id, document)
    return document.id


def count(session: Session, model: type[Base], *conditions: ColumnElement[bool]) -> int:
    query = select(func.count()).select_from(model).where(*conditions)
    return session.execute(query).scalar_one()


# --- crawls ---


def test_a_new_crawl_is_running_with_zero_counters(session: Session) -> None:
    crawl = session.get_one(Crawl, create_crawl(session, "full"))
    assert (crawl.mode, crawl.status) == ("full", "running")
    assert crawl.started_at is not None
    assert (crawl.pages_queued, crawl.pages_fetched, crawl.pages_failed) == (0, 0, 0)


def test_counters_add_up(session: Session) -> None:
    crawl_id = create_crawl(session, "full")
    count_fetch(session, crawl_id, ok=True)
    count_fetch(session, crawl_id, ok=True)
    count_fetch(session, crawl_id, ok=False)
    record_queued(session, crawl_id, 5)
    record_queued(session, crawl_id, 3)  # a late, older report never lowers the count

    crawl = session.get_one(Crawl, crawl_id)
    session.refresh(crawl)
    assert (crawl.pages_queued, crawl.pages_fetched, crawl.pages_failed) == (5, 2, 1)


def test_a_crawl_finishes_once(session: Session) -> None:
    crawl_id = create_crawl(session, "full")

    assert finish_crawl(session, crawl_id, 7) is True
    assert finish_crawl(session, crawl_id, 7) is False  # the last two jobs both saw 0 left

    crawl = session.get_one(Crawl, crawl_id)
    session.refresh(crawl)
    assert (crawl.status, crawl.pages_queued) == ("finished", 7)
    assert crawl.finished_at is not None


# --- fetches ---


def test_a_second_answer_for_the_same_crawl_and_page_is_refused(session: Session) -> None:
    crawl_id = create_crawl(session, "full")
    page_id, url = new_page(session)

    assert save_fetch(session, crawl_id=crawl_id, page_id=page_id, result=answer(url)) is True
    assert save_fetch(session, crawl_id=crawl_id, page_id=page_id, result=answer(url)) is False
    assert count(session, Fetch, Fetch.page_id == page_id) == 1


def test_get_fetch_returns_the_saved_answer_or_none(session: Session) -> None:
    crawl_id = create_crawl(session, "full")
    page_id, url = new_page(session)
    assert get_fetch(session, crawl_id=crawl_id, page_id=page_id) is None

    save_fetch(session, crawl_id=crawl_id, page_id=page_id, result=answer(url, status=404))

    fetch = get_fetch(session, crawl_id=crawl_id, page_id=page_id)
    assert fetch is not None
    assert (fetch.status_code, fetch.raw_html, fetch.etag) == (404, None, '"v1"')


# --- links and outbox ---


def test_the_same_links_saved_twice_are_stored_once(session: Session) -> None:
    document = new_document(session)
    links = [
        FoundLink(target_url="http://testsite:8000/docs/2", text="Next"),
        FoundLink(target_url="http://testsite:8000/docs/2", text="page 2"),  # other text
    ]
    save_links(session, document, links)
    save_links(session, document, links)
    save_links(session, document, [])

    assert count(session, Link, Link.document_id == document) == 2


def test_a_document_is_announced_once(session: Session) -> None:
    document = new_document(session)
    add_document_event(session, document, "created")
    add_document_event(session, document, "created")
    assert count(session, DocumentEvent, DocumentEvent.document_id == document) == 1


# --- dead letters ---


def test_a_failed_url_is_dead_lettered_once_per_crawl(session: Session) -> None:
    crawl_id = create_crawl(session, "full")
    url = "http://testsite:8000/hang"
    payload = {"crawl_id": crawl_id, "url": url}

    first = save_dead_letter(
        session, crawl_id=crawl_id, url=url, error="timed out", attempts=1, payload=payload
    )
    again = save_dead_letter(
        session, crawl_id=crawl_id, url=url, error="timed out", attempts=1, payload=payload
    )

    assert (first, again) == (True, False)
    row = session.execute(select(DeadLetter).where(DeadLetter.crawl_id == crawl_id)).scalar_one()
    assert (row.url, row.last_error, row.attempts, row.payload) == (url, "timed out", 1, payload)


def test_a_url_failing_again_after_an_admin_retry_is_counted_again(session: Session) -> None:
    crawl_id = create_crawl(session, "full")
    url = "http://testsite:8000/flaky/x"

    def fail(error: str) -> bool:
        return save_dead_letter(
            session, crawl_id=crawl_id, url=url, error=error, attempts=4, payload={"url": url}
        )

    assert fail("HTTP 503") is True
    row = session.execute(select(DeadLetter).where(DeadLetter.crawl_id == crawl_id)).scalar_one()
    row.retried_at = FETCHED_AT  # an admin sent it back
    session.flush()

    assert fail("HTTP 502") is True  # a new failure after the retry
    assert fail("HTTP 502") is False  # a copy of that same failure
    session.expire_all()
    again = session.execute(select(DeadLetter).where(DeadLetter.crawl_id == crawl_id)).scalar_one()
    assert (again.attempts, again.last_error, again.retried_at) == (8, "HTTP 502", None)
