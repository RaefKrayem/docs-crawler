"""The writes one crawled page makes: each must be safe to run twice."""

import uuid
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from docs_crawler.crawler.fetch import FetchResult
from docs_crawler.crawler.links import Link as FoundLink
from docs_crawler.db.models import (
    Base,
    Crawl,
    DeadLetter,
    DocumentEvent,
    Fetch,
    Link,
    Page,
    User,
)
from docs_crawler.db.repository import (
    CrawlAlreadyStartedError,
    add_document_event,
    count_fetch,
    create_crawl,
    document_links,
    finish_crawl,
    get_crawl,
    get_fetch,
    latest_document,
    mark_page_removed,
    mark_unseen_pages_removed,
    page_validators,
    record_queued,
    save_dead_letter,
    save_document,
    save_fetch,
    save_links,
    update_page_after_fetch,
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


def new_crawl(session: Session, **changes: object) -> int:
    values: dict[str, object] = {
        "site": "testsite",
        "mode": "full",
        "max_pages": 1000,
        "seeds": ["http://testsite:8000/docs/1"],
    }
    return create_crawl(session, **(values | changes))  # type: ignore[arg-type]  # test values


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
    crawl = session.get_one(Crawl, new_crawl(session))
    assert (crawl.site, crawl.mode, crawl.status) == ("testsite", "full", "running")
    assert (crawl.max_pages, crawl.seeds) == (1000, ["http://testsite:8000/docs/1"])
    assert crawl.started_at is not None
    assert (crawl.pages_queued, crawl.pages_fetched, crawl.pages_failed) == (0, 0, 0)


def test_counters_add_up(session: Session) -> None:
    crawl_id = new_crawl(session)
    count_fetch(session, crawl_id, ok=True)
    count_fetch(session, crawl_id, ok=True)
    count_fetch(session, crawl_id, ok=False)
    record_queued(session, crawl_id, 5)
    record_queued(session, crawl_id, 3)  # a late, older report never lowers the count

    crawl = session.get_one(Crawl, crawl_id)
    session.refresh(crawl)
    assert (crawl.pages_queued, crawl.pages_fetched, crawl.pages_failed) == (5, 2, 1)


def test_a_crawl_finishes_once(session: Session) -> None:
    crawl_id = new_crawl(session)

    assert finish_crawl(session, crawl_id, 7) is True
    assert finish_crawl(session, crawl_id, 7) is False  # the last two jobs both saw 0 left

    crawl = session.get_one(Crawl, crawl_id)
    session.refresh(crawl)
    assert (crawl.status, crawl.pages_queued) == ("finished", 7)
    assert crawl.finished_at is not None


def test_an_idempotency_key_starts_one_crawl_per_admin(session: Session) -> None:
    admin, other_admin = (
        User(username=f"admin-{uuid4().hex[:8]}", password_hash="not-a-hash", role="admin")
        for _ in range(2)
    )
    session.add_all([admin, other_admin])
    session.flush()
    first = new_crawl(session, requested_by=admin.id, idempotency_key="key-1")

    with pytest.raises(CrawlAlreadyStartedError) as repeat:
        new_crawl(session, requested_by=admin.id, idempotency_key="key-1")

    assert repeat.value.crawl_id == first
    with_key_1 = select(func.count()).where(Crawl.idempotency_key == "key-1")
    assert session.scalar(with_key_1.where(Crawl.requested_by == admin.id)) == 1
    # A key is the admin's own; a new key, or none at all, is a new crawl.
    assert new_crawl(session, requested_by=other_admin.id, idempotency_key="key-1") != first
    assert new_crawl(session, requested_by=admin.id, idempotency_key="key-2") != first
    assert new_crawl(session) != new_crawl(session)


# --- fetches ---


def test_a_second_answer_for_the_same_crawl_and_page_is_refused(session: Session) -> None:
    crawl_id = new_crawl(session)
    page_id, url = new_page(session)

    assert save_fetch(session, crawl_id=crawl_id, page_id=page_id, result=answer(url)) is True
    assert save_fetch(session, crawl_id=crawl_id, page_id=page_id, result=answer(url)) is False
    assert count(session, Fetch, Fetch.page_id == page_id) == 1


def test_get_fetch_returns_the_saved_answer_or_none(session: Session) -> None:
    crawl_id = new_crawl(session)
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
    crawl_id = new_crawl(session)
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
    crawl_id = new_crawl(session)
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


# --- versions and removed pages ---


def store_version(session: Session, page_id: int, url: str, version: int, text: str) -> uuid.UUID:
    blocks: list[Block] = [ParagraphBlock(heading_path=["t"], text=text)]
    document = CleanDocument(
        id=document_id(url, version),
        url=url,
        site="testsite",
        title="t",
        blocks=blocks,
        content_hash=content_hash("t", blocks),
        crawled_at=FETCHED_AT,
        version=version,
        site_fields={},
    )
    assert save_document(session, page_id, document)
    return document.id


def test_the_latest_version_is_the_highest_one(session: Session) -> None:
    page_id, url = new_page(session)
    assert latest_document(session, page_id) is None

    store_version(session, page_id, url, 1, "Old text.")
    newest = store_version(session, page_id, url, 2, "New text.")

    latest = latest_document(session, page_id)
    assert latest is not None
    assert (latest.id, latest.version) == (newest, 2)


def test_a_versions_links_come_back_in_page_order(session: Session) -> None:
    document = new_document(session)
    links = [
        FoundLink(target_url="http://testsite:8000/docs/9", text="Next"),
        FoundLink(target_url="http://testsite:8000/docs/2", text="see also"),
    ]
    save_links(session, document, links)
    assert document_links(session, document) == links


def test_a_2xx_answer_brings_new_validators_and_a_304_keeps_them(session: Session) -> None:
    page_id, url = new_page(session)
    update_page_after_fetch(session, page_id, answer(url))
    assert page_validators(session, page_id) == ('"v1"', None)

    not_modified = FetchResult(
        url=url,
        final_url=url,
        status=304,
        html=None,
        etag=None,
        last_modified=None,
        retry_after=None,
        fetched_at=FETCHED_AT,
    )
    update_page_after_fetch(session, page_id, not_modified)
    assert page_validators(session, page_id) == ('"v1"', None)


def test_a_removed_page_that_answers_again_is_not_removed_anymore(session: Session) -> None:
    page_id, url = new_page(session)
    mark_page_removed(session, page_id, FETCHED_AT)
    mark_page_removed(session, page_id, datetime(2026, 12, 1, tzinfo=UTC))  # keeps the first
    page = session.get_one(Page, page_id)
    session.refresh(page)
    assert page.removed_at == FETCHED_AT

    update_page_after_fetch(session, page_id, answer(url))
    session.expire_all()
    assert session.get_one(Page, page_id).removed_at is None


def test_only_pages_a_crawl_neither_fetched_nor_gave_up_on_are_marked_removed(
    session: Session,
) -> None:
    site = f"http://{uuid4().hex}.test/"
    pages = {
        name: upsert_page(session, site="testsite", url=f"{site}{name}")
        for name in ("fetched", "dead-lettered", "unseen")
    }
    other = upsert_page(session, site="testsite", url=f"http://{uuid4().hex}.test/unseen")
    crawl_id = new_crawl(session)
    save_fetch(
        session, crawl_id=crawl_id, page_id=pages["fetched"], result=answer(f"{site}fetched")
    )
    save_dead_letter(
        session,
        crawl_id=crawl_id,
        url=f"{site}dead-lettered",
        error="HTTP 503",
        attempts=4,
        payload={},
    )

    assert mark_unseen_pages_removed(session, get_crawl(session, crawl_id), [site]) == 1

    session.expire_all()
    removed = {name for name, page_id in pages.items() if session.get_one(Page, page_id).removed_at}
    assert removed == {"unseen"}
    assert session.get_one(Page, other).removed_at is None  # another prefix: not this crawl's
