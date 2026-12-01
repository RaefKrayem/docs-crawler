"""Documents, versions, search and crawls through the API (rolled-back database)."""

import random
import re
import string
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from docs_crawler.crawler.fetch import FetchResult
from docs_crawler.crawler.links import Link
from docs_crawler.db.models import RejectedDocument
from docs_crawler.db.repository import (
    count_fetch,
    create_crawl,
    save_document,
    save_fetch,
    save_links,
    upsert_page,
)
from docs_crawler.processing.blocks import Block, CodeBlock, ParagraphBlock
from docs_crawler.processing.hashing import content_hash
from docs_crawler.processing.schema import CleanDocument, document_id

pytestmark = pytest.mark.integration

FUTURE = datetime(2099, 1, 1, tzinfo=UTC)  # newer than any real crawl: listed first


def store(
    session: Session, url: str, title: str, text_: str, version: int = 1, when: datetime = FUTURE
) -> tuple[int, CleanDocument]:
    page_id = upsert_page(session, site="testsite", url=url)
    blocks: list[Block] = [
        ParagraphBlock(heading_path=[title], text=text_),
        CodeBlock(heading_path=[title], language="html", text="<b>bold</b>"),
    ]
    document = CleanDocument(
        id=document_id(url, version),
        url=url,
        site="testsite",
        title=title,
        blocks=blocks,
        content_hash=content_hash(title + text_, blocks),
        crawled_at=when,
        version=version,
        site_fields={"kind": "test"},
    )
    assert save_document(session, page_id, document)
    return page_id, document


def unique_word() -> str:
    """A word no page contains. Letters only: Postgres reads a hex string such as
    "3e45af00..." as a number (3e45) plus a word, which would split the marker."""
    return "".join(random.choices(string.ascii_lowercase, k=20))


def page_url() -> str:
    return f"http://testsite:8000/test/{uuid.uuid4().hex}"


# --- documents ---


def test_without_a_login_documents_are_not_shown(viewer: TestClient) -> None:
    viewer.cookies.clear()
    assert viewer.get("/api/documents").status_code == 401
    assert viewer.get("/api/search", params={"q": "json"}).status_code == 401


def test_the_list_shows_each_pages_latest_version_newest_first(
    viewer: TestClient, session: Session
) -> None:
    older, newer = page_url(), page_url()
    store(session, older, "Older page", "x", when=FUTURE)
    store(session, newer, "Newer page", "x", when=FUTURE + timedelta(days=1))
    store(session, newer, "Newer page v2", "y", version=2, when=FUTURE + timedelta(days=2))

    answer = viewer.get("/api/documents", params={"site": "testsite", "limit": 2}).json()

    assert [(item["url"], item["version"]) for item in answer["items"]] == [(newer, 2), (older, 1)]
    assert answer["total"] >= 2
    second_page = viewer.get("/api/documents", params={"site": "testsite", "limit": 1, "offset": 1})
    assert second_page.json()["items"][0]["url"] == older


def test_a_document_comes_with_its_content_links_and_versions(
    viewer: TestClient, session: Session
) -> None:
    url = page_url()
    store(session, url, "Page", "First text.")
    _, latest = store(session, url, "Page", "Second text.", version=2)
    save_links(session, latest.id, [Link(target_url="http://testsite:8000/docs/1", text="one")])

    detail = viewer.get(f"/api/documents/{latest.id}").json()
    versions = viewer.get(f"/api/documents/{latest.id}/versions").json()

    assert (detail["title"], detail["version"], detail["site_fields"]) == (
        "Page",
        2,
        {"kind": "test"},
    )
    assert [block["type"] for block in detail["blocks"]] == ["paragraph", "code"]
    assert detail["links"] == [{"target_url": "http://testsite:8000/docs/1", "text": "one"}]
    assert detail["page_removed_at"] is None
    assert [version["version"] for version in versions] == [1, 2]
    assert versions[0]["content_hash"] != versions[1]["content_hash"]


def test_linked_from_lists_the_documents_pointing_to_a_page(
    viewer: TestClient, session: Session
) -> None:
    target_url, source_url = page_url(), page_url()
    _, target = store(session, target_url, "Target", "t")
    _, source = store(session, source_url, "Source", "s")
    save_links(session, source.id, [Link(target_url=target_url, text="see the target")])

    linking = viewer.get(f"/api/documents/{target.id}/linked-from").json()

    assert [item["url"] for item in linking] == [source_url]


def test_the_raw_html_is_the_latest_answer(viewer: TestClient, session: Session) -> None:
    url = page_url()
    page_id, _ = store(session, url, "Raw", "r")
    crawl_id = create_crawl(session, site="testsite", mode="full", max_pages=10, seeds=[url])
    answer = FetchResult(
        url=url,
        final_url=url,
        status=200,
        html="<main>raw</main>",
        etag=None,
        last_modified=None,
        retry_after=None,
        fetched_at=FUTURE,
    )
    save_fetch(session, crawl_id=crawl_id, page_id=page_id, result=answer)

    raw = viewer.get(f"/api/pages/{page_id}/raw").json()

    assert (raw["status_code"], raw["raw_html"], raw["url"]) == (200, "<main>raw</main>", url)


@pytest.mark.parametrize(
    "path",
    [
        f"/api/documents/{uuid.uuid4()}",
        f"/api/documents/{uuid.uuid4()}/versions",
        "/api/pages/-1/raw",
    ],
)
def test_a_missing_document_or_page_is_404(viewer: TestClient, path: str) -> None:
    assert viewer.get(path).status_code == 404


# --- search ---


def test_search_finds_words_by_their_stem_and_highlights_them(
    viewer: TestClient, session: Session
) -> None:
    marker = unique_word()
    store(session, page_url(), f"{marker} encoders", f"Serializing objects with {marker} is easy.")

    hits = viewer.get("/api/search", params={"q": f"{marker} serialize"}).json()["hits"]

    assert len(hits) == 1
    assert f"<mark>{marker}</mark>" in hits[0]["title_html"]
    assert "<mark>Serializing</mark>" in hits[0]["snippet_html"]


def test_search_snippets_carry_no_html_but_their_marks(
    viewer: TestClient, session: Session
) -> None:
    marker = unique_word()
    store(session, page_url(), "Escaping", f"{marker} <script>alert(1)</script> if a < b && c > d")

    snippet = viewer.get("/api/search", params={"q": marker}).json()["hits"][0]["snippet_html"]

    assert set(re.findall(r"<[^>]*>", snippet)) == {"<mark>", "</mark>"}
    assert "a &lt; b &amp;&amp; c &gt; d" in snippet  # text that looks like code stays text


def test_search_filters_by_site_and_excludes_words(viewer: TestClient, session: Session) -> None:
    marker = unique_word()
    store(session, page_url(), "Plain", f"{marker} alpha")
    store(session, page_url(), "Other", f"{marker} beta")

    assert len(viewer.get("/api/search", params={"q": f"{marker} -beta"}).json()["hits"]) == 1
    assert viewer.get("/api/search", params={"q": marker, "site": "mdn"}).json()["hits"] == []


def test_a_title_match_ranks_above_a_body_match(viewer: TestClient, session: Session) -> None:
    marker = unique_word()
    store(session, page_url(), "Body only", f"The word {marker} is here.")
    store(session, page_url(), f"{marker} in the title", "Nothing else.")

    titles = [
        hit["title"] for hit in viewer.get("/api/search", params={"q": marker}).json()["hits"]
    ]

    assert titles == [f"{marker} in the title", "Body only"]


def test_only_the_latest_version_of_a_page_is_found(viewer: TestClient, session: Session) -> None:
    marker, url = unique_word(), page_url()
    store(session, url, "Old", f"{marker} gone now")
    store(session, url, "New", "replaced text", version=2)

    assert viewer.get("/api/search", params={"q": marker}).json()["hits"] == []


def test_an_empty_query_is_refused(viewer: TestClient) -> None:
    assert viewer.get("/api/search", params={"q": ""}).status_code == 422


def test_the_search_index_can_answer_the_query(session: Session) -> None:
    session.execute(text("SET LOCAL enable_seqscan = off"))  # a tiny table would be scanned
    query = "SELECT id FROM documents WHERE search @@ websearch_to_tsquery('english', 'json')"
    plan = session.execute(text(f"EXPLAIN {query}")).scalars()
    assert "ix_documents_search" in "\n".join(plan)


# --- crawls ---


def test_crawls_are_listed_newest_first_with_their_progress(
    viewer: TestClient, session: Session
) -> None:
    first = create_crawl(
        session, site="testsite", mode="full", max_pages=10, seeds=["http://testsite:8000/docs/1"]
    )
    second = create_crawl(
        session,
        site="mdn",
        mode="incremental",
        max_pages=5,
        seeds=["https://developer.mozilla.org/en-US/docs/Web/HTML/Reference"],
    )

    listed = [crawl["id"] for crawl in viewer.get("/api/crawls", params={"limit": 2}).json()]

    assert listed == [second, first]


def test_a_crawls_detail_counts_documents_rejections_and_dead_letters(
    viewer: TestClient, session: Session
) -> None:
    url = page_url()
    crawl_id = create_crawl(session, site="testsite", mode="full", max_pages=10, seeds=[url])
    page_id, _ = store(session, url, "Stored", "s", when=FUTURE)
    answer = FetchResult(
        url=url,
        final_url=url,
        status=200,
        html="<main/>",
        etag=None,
        last_modified=None,
        retry_after=None,
        fetched_at=FUTURE,
    )
    save_fetch(session, crawl_id=crawl_id, page_id=page_id, result=answer)
    count_fetch(session, crawl_id, ok=True)
    session.add(RejectedDocument(crawl_id=crawl_id, url=page_url(), reason="title: missing"))
    session.flush()

    detail = viewer.get(f"/api/crawls/{crawl_id}").json()

    assert (detail["status"], detail["pages_fetched"], detail["documents_stored"]) == (
        "running",
        1,
        1,
    )
    assert detail["rejected"] == 1
    assert detail["last_rejections"][0]["reason"] == "title: missing"
    assert (detail["dead_letters"], detail["seeds"]) == (0, [url])
    assert viewer.get("/api/crawls/-1").status_code == 404
