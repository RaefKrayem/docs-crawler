from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from docs_crawler.db.models import Crawl, Document, Fetch
from docs_crawler.db.repository import save_document, upsert_page
from docs_crawler.processing.blocks import Block, ParagraphBlock
from docs_crawler.processing.hashing import content_hash
from docs_crawler.processing.schema import CleanDocument, document_id

pytestmark = pytest.mark.integration

CRAWLED_AT = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


def unique_url() -> str:
    """A URL no other test, and no real crawl, will ever use."""
    return f"https://docs.python.org/3/test/{uuid4().hex}.html"


def make_document(url: str, version: int, title: str, text: str) -> CleanDocument:
    blocks: list[Block] = [ParagraphBlock(heading_path=[title], text=text)]
    return CleanDocument(
        id=document_id(url, version),
        url=url,
        site="python_docs",
        title=title,
        blocks=blocks,
        content_hash=content_hash(title, blocks),
        crawled_at=CRAWLED_AT,
        version=version,
        site_fields={"module": "json"},
    )


def count_documents(session: Session, page_id: int) -> int:
    query = select(func.count()).select_from(Document).where(Document.page_id == page_id)
    return session.execute(query).scalar_one()


# --- pages ---


def test_upsert_page_twice_returns_the_same_id(session: Session) -> None:
    url = unique_url()
    first = upsert_page(session, site="python_docs", url=url)
    assert upsert_page(session, site="python_docs", url=url) == first


def test_upsert_page_gives_different_urls_different_ids(session: Session) -> None:
    first = upsert_page(session, site="python_docs", url=unique_url())
    assert upsert_page(session, site="python_docs", url=unique_url()) != first


# --- documents ---


def test_saving_the_same_document_twice_stores_one_row(session: Session) -> None:
    url = unique_url()
    page_id = upsert_page(session, site="python_docs", url=url)
    document = make_document(url, 1, "json", "Encode Python objects as JSON.")

    assert save_document(session, page_id, document) is True
    assert save_document(session, page_id, document) is False  # the re-run job
    assert count_documents(session, page_id) == 1


def test_saved_document_keeps_its_fields(session: Session) -> None:
    url = unique_url()
    page_id = upsert_page(session, site="python_docs", url=url)
    document = make_document(url, 1, "json", "Encode Python objects as JSON.")
    save_document(session, page_id, document)

    row = session.get_one(Document, document.id)
    assert (row.version, row.title, row.content_hash) == (1, "json", document.content_hash)
    assert row.blocks == [block.model_dump(mode="json") for block in document.blocks]
    assert row.body_text == "Encode Python objects as JSON."
    assert row.site_fields == {"module": "json"}
    assert row.crawled_at == CRAWLED_AT


def test_a_new_version_with_new_content_is_a_second_row(session: Session) -> None:
    url = unique_url()
    page_id = upsert_page(session, site="python_docs", url=url)
    save_document(session, page_id, make_document(url, 1, "json", "Old text."))

    assert save_document(session, page_id, make_document(url, 2, "json", "New text.")) is True
    assert count_documents(session, page_id) == 2


def test_a_new_version_with_unchanged_content_is_refused(session: Session) -> None:
    url = unique_url()
    page_id = upsert_page(session, site="python_docs", url=url)
    save_document(session, page_id, make_document(url, 1, "json", "Same text."))

    assert save_document(session, page_id, make_document(url, 2, "json", "Same text.")) is False
    assert count_documents(session, page_id) == 1


# --- fetches ---


def test_a_second_fetch_for_the_same_crawl_and_page_is_refused(session: Session) -> None:
    url = unique_url()
    page_id = upsert_page(session, site="python_docs", url=url)
    crawl = Crawl(site="testsite", mode="full", max_pages=10, seeds=[])
    session.add(crawl)
    session.flush()

    def fetch() -> Fetch:
        return Fetch(
            crawl_id=crawl.id,
            page_id=page_id,
            status_code=200,
            fetched_at=CRAWLED_AT,
            final_url=url,
            raw_html="<html></html>",
        )

    session.add(fetch())
    session.flush()
    # begin_nested: only this savepoint is rolled back, the test's transaction lives on
    with (
        pytest.raises(IntegrityError, match="uq_fetches_crawl_id_page_id"),
        session.begin_nested(),
    ):
        session.add(fetch())
    rows = select(func.count()).select_from(Fetch).where(Fetch.page_id == page_id)
    assert session.execute(rows).scalar_one() == 1


# --- full-text search ---


def search(session: Session, words: str) -> list[str]:
    """Return the titles of matching documents, best match first."""
    query = func.websearch_to_tsquery("english", words)
    statement = (
        select(Document.title)
        .where(Document.search.bool_op("@@")(query))
        .order_by(func.ts_rank(Document.search, query).desc())
    )
    return list(session.execute(statement).scalars())


def test_search_finds_a_saved_document_by_stemmed_words(session: Session) -> None:
    url = unique_url()
    page_id = upsert_page(session, site="python_docs", url=url)
    title = f"json {uuid4().hex} JSON encoder and decoder"
    save_document(session, page_id, make_document(url, 1, title, "Serialize obj to a stream."))

    assert title in search(session, "json encoder")
    assert title in search(session, "serializing streams")  # matched by word stem
    assert title not in search(session, "json -encoder")  # websearch syntax: exclude a word


def test_search_ranks_a_title_match_above_a_body_match(session: Session) -> None:
    marker = uuid4().hex  # a word only these two documents contain
    in_title = f"{marker} in the title"
    in_body = "Unrelated heading"
    for title, text in [(in_body, f"The word {marker} is in the body."), (in_title, "Body.")]:
        url = unique_url()
        save_document(
            session,
            upsert_page(session, site="python_docs", url=url),
            make_document(url, 1, title, text),
        )

    assert search(session, marker) == [in_title, in_body]
