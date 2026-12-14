"""Hybrid search through the API: keyword and vector lists fused, filters, the query cache,
and the question embedded by a model worker (a fake one, answering through the real Redis).

The test chunks get hand-made vectors around one axis, so they are the question's nearest
neighbours even in a database full of real chunks, whose vectors point elsewhere.
"""

import hashlib
import math
import random
import string
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from typing import Any, cast
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from redis import Redis
from sqlalchemy import Select, select, text
from sqlalchemy.orm import Session

from docs_crawler.api.deps import get_query_embedder
from docs_crawler.config import get_settings
from docs_crawler.db.models import EMBED_DIM, Chunk, Chunker
from docs_crawler.db.repository import save_document, upsert_page
from docs_crawler.llm.errors import ModelCallError, ModelRateLimitedError
from docs_crawler.processing.blocks import Block, ParagraphBlock
from docs_crawler.processing.clean import Site
from docs_crawler.processing.hashing import content_hash
from docs_crawler.processing.schema import CleanDocument, document_id
from docs_crawler.rag.query_embedding import QueuedQueryEmbedder, embed_and_reply
from docs_crawler.rag.search import (
    TERM_COUNTS,
    TermCounts,
    any_term,
    hybrid_search,
    question_terms,
)

pytestmark = pytest.mark.integration

FAKE_MODEL = "fake-embed"


def axis(weight: float = 1.0) -> list[float]:
    """A length-1 vector at cosine `weight` from the question's vector (the first axis)."""
    vector = [0.0] * EMBED_DIM
    vector[0], vector[1] = weight, math.sqrt(1 - weight**2)
    return vector


QUESTION_VECTOR = axis()


class FakeEmbedder:
    model = FAKE_MODEL
    dimensions = EMBED_DIM

    def __init__(self, error: ModelCallError | None = None) -> None:
        self.calls = 0
        self._error = error

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        raise AssertionError("search embeds questions only")

    def embed_query(self, text: str) -> list[float]:
        self.calls += 1
        if self._error is not None:
            raise self._error
        return QUESTION_VECTOR


@pytest.fixture
def marker() -> str:
    """A word no real chunk contains, so only the test's chunks match it."""
    return "zq" + "".join(random.choices(string.ascii_lowercase, k=10))


@pytest.fixture(autouse=True)
def forget_cached_questions(redis_client: Redis) -> Iterator[None]:
    TERM_COUNTS.forget()  # counts kept from another test's rolled-back chunks
    yield
    TERM_COUNTS.forget()
    keys = list(redis_client.scan_iter(f"query-embedding:{FAKE_MODEL}:*"))
    if keys:
        redis_client.delete(*keys)


def save_chunk(
    session: Session,
    words: str,
    embedding: list[float] | None,
    *,
    site: Site = "python_docs",
    chunker: Chunker = "section",
    is_current: bool = True,
) -> int:
    """A chunk of a new document of its own; returns its id."""
    url = f"https://docs.python.org/3/test/{uuid4().hex}.html"
    if site == "mdn":
        url = f"https://developer.mozilla.org/en-US/docs/test/{uuid4().hex}"
    page_id = upsert_page(session, site=site, url=url)
    blocks: list[Block] = [ParagraphBlock(heading_path=["test"], text=words)]
    document = CleanDocument(
        id=document_id(url, 1),
        url=url,
        site=site,
        title="test",
        blocks=blocks,
        content_hash=content_hash("test", blocks),
        crawled_at=datetime(2026, 12, 13, tzinfo=UTC),
        version=1,
        site_fields={"section": "test"}
        if site == "mdn"
        else {"module": "json", "docs_version": "3.15.2"},
    )
    save_document(session, page_id, document)
    chunk = Chunk(
        document_id=document.id,
        page_id=page_id,
        version=1,
        site=site,
        url=url,
        chunker=chunker,
        position=0,
        heading_path=["test"],
        text=words,
        text_hash=hashlib.sha256(words.encode()).hexdigest(),
        token_estimate=10,
        embedding=embedding,
        is_current=is_current,
    )
    session.add(chunk)
    session.flush()
    return chunk.id


def queued(
    redis: Redis, embedder: FakeEmbedder, sent: list[str] | None = None
) -> QueuedQueryEmbedder:
    """The API's embedder, with a model worker that answers at once, in this process."""

    def worker(question: str, reply_to: str, expires: float) -> None:
        if sent is not None:
            sent.append(question)
        embed_and_reply(redis, embedder, question, reply_to)

    return QueuedQueryEmbedder(redis, worker, FAKE_MODEL, EMBED_DIM, timeout=5)


def search(
    viewer: TestClient, embedder: QueuedQueryEmbedder | None, q: str, **params: str
) -> dict[str, Any]:
    cast(FastAPI, viewer.app).dependency_overrides[get_query_embedder] = lambda: embedder
    response = viewer.get("/api/search/hybrid", params={"q": q, **params})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def ids(body: dict[str, Any]) -> list[int]:
    return [hit["chunk_id"] for hit in body["hits"]]


def test_a_chunk_found_both_ways_ranks_above_one_found_one_way(
    viewer: TestClient, session: Session, marker: str, redis_client: Redis
) -> None:
    both = save_chunk(session, f"{marker} parses {marker} text", axis(0.99))
    meaning_only = save_chunk(session, "turns a document into objects", axis(1.0))
    words_only = save_chunk(session, f"{marker} is mentioned once", None)  # not embedded

    body = search(viewer, queued(redis_client, FakeEmbedder()), marker)

    assert body["vector"] is True
    assert ids(body)[:3] == [both, meaning_only, words_only]
    first, second, third = body["hits"][:3]
    assert (first["keyword_rank"], first["vector_rank"]) == (1, 2)
    assert (second["keyword_rank"], second["vector_rank"]) == (None, 1)
    assert (third["keyword_rank"], third["vector_rank"], third["distance"]) == (2, None, None)
    assert second["distance"] == pytest.approx(0, abs=1e-6)
    assert first["score"] > second["score"] > third["score"]


def test_old_versions_and_the_other_chunker_are_not_searched(
    viewer: TestClient, session: Session, marker: str, redis_client: Redis
) -> None:
    current = save_chunk(session, f"{marker} current", axis(0.99))
    old = save_chunk(session, f"{marker} old", axis(1.0), is_current=False)
    window = save_chunk(session, f"{marker} window", axis(1.0), chunker="window")

    found = ids(search(viewer, queued(redis_client, FakeEmbedder()), marker))
    assert current in found
    assert old not in found
    assert window not in found
    assert window in ids(
        search(viewer, queued(redis_client, FakeEmbedder()), marker, chunker="window")
    )


def test_the_site_filter_applies_to_both_lists(
    viewer: TestClient, session: Session, marker: str, redis_client: Redis
) -> None:
    python = save_chunk(session, f"{marker} python", axis(0.99))
    mdn = save_chunk(session, f"{marker} mdn", axis(1.0), site="mdn")

    only_python = ids(
        search(viewer, queued(redis_client, FakeEmbedder()), marker, site="python_docs")
    )
    assert python in only_python
    assert mdn not in only_python
    assert ids(search(viewer, queued(redis_client, FakeEmbedder()), marker, site="mdn"))[0] == mdn


def test_the_same_question_is_embedded_once(
    viewer: TestClient, session: Session, marker: str, redis_client: Redis
) -> None:
    save_chunk(session, f"{marker} cached", axis(1.0))
    embedder, sent = FakeEmbedder(), list[str]()
    worker = queued(redis_client, embedder, sent)

    first = search(viewer, worker, f"what is {marker}")
    second = search(viewer, worker, f"what  is {marker} ")  # the same words

    assert embedder.calls == 1
    assert sent == [f"what is {marker}"]  # the second came from the cache, with no job
    assert first["vector"] is second["vector"] is True
    assert ids(first) == ids(second)


def test_when_the_model_fails_the_keyword_matches_are_still_returned(
    viewer: TestClient, session: Session, marker: str, redis_client: Redis
) -> None:
    chunk = save_chunk(session, f"{marker} still found", axis(1.0))

    body = search(viewer, queued(redis_client, FakeEmbedder(ModelRateLimitedError(30))), marker)

    assert body["vector"] is False
    assert body["vector_error"] == "model rate limit: next call allowed in 30.0 s"
    assert ids(body) == [chunk]
    assert body["hits"][0]["vector_rank"] is None
    assert body["hits"][0]["distance"] is None


def test_when_no_worker_answers_in_time_the_keyword_matches_are_returned(
    viewer: TestClient, session: Session, marker: str
) -> None:
    chunk = save_chunk(session, f"{marker} found without a worker", axis(1.0))
    jobs: list[tuple[str, str, float]] = []
    # A client that gives up on a read after 1.5 s, shorter than the wait: the wait must
    # still last its full time (the real client gives up after 5 s, the search waits 10).
    impatient = Redis.from_url(get_settings().redis_url, decode_responses=True, socket_timeout=1.5)
    nobody = QueuedQueryEmbedder(
        impatient, lambda *job: jobs.append(job), FAKE_MODEL, EMBED_DIM, timeout=2.5
    )

    with impatient:
        body = search(viewer, nobody, marker)

    assert body["vector"] is False
    assert body["vector_error"].startswith("no model worker embedded the question within 2.5 s")
    assert ids(body) == [chunk]
    [(question, _, expires)] = jobs
    assert (question, expires) == (marker, 2.5)  # the job expires when the search stops waiting


def test_without_an_api_key_search_says_why_it_has_no_vectors(
    viewer: TestClient, session: Session, marker: str
) -> None:
    save_chunk(session, f"{marker} no key", axis(1.0))
    body = search(viewer, None, marker)
    assert body["vector"] is False
    assert "QWEN_API_KEY" in body["vector_error"]
    assert len(body["hits"]) == 1


def test_a_chunk_needs_only_some_of_the_question_words(
    viewer: TestClient, session: Session, marker: str
) -> None:
    other = marker[::-1]
    most = save_chunk(session, f"{marker} and {other} together", None)
    some = save_chunk(session, f"only {other} here", None)

    body = search(viewer, None, f"is {marker} with {other}?")  # the rest are stop words

    assert ids(body) == [most, some]
    assert [hit["keyword_rank"] for hit in body["hits"]] == [1, 2]


def test_a_rare_word_outranks_a_common_one(
    viewer: TestClient, session: Session, marker: str
) -> None:
    common, rare = marker, marker[::-1]
    for _ in range(5):
        save_chunk(session, f"{common} appears in many chunks", None)
    repeats_common = save_chunk(session, f"{common} {common} {common} again and again", None)
    holds_rare = save_chunk(session, f"only {rare} here", None)

    body = search(viewer, None, f"{common} {rare}")

    assert ids(body)[:2] == [holds_rare, repeats_common]


def test_word_counts_are_kept_until_they_expire(session: Session, marker: str) -> None:
    now = [0.0]
    counts = TermCounts(seconds=60, clock=lambda: now[0])
    terms = question_terms(session, marker)
    save_chunk(session, marker, None)
    first = counts.weights(session, terms, None, "section")

    save_chunk(session, marker, None)
    assert counts.weights(session, terms, None, "section") == first  # kept, not counted
    now[0] = 61
    assert counts.weights(session, terms, None, "section")[terms[0]] < first[terms[0]]


def test_a_question_of_stop_words_finds_no_keyword_match(viewer: TestClient) -> None:
    assert search(viewer, None, "what is the")["hits"] == []


def test_the_vector_search_walks_the_index_wide_enough(session: Session, marker: str) -> None:
    save_chunk(session, f"{marker} anything", axis(1.0))
    hybrid_search(session, marker, QUESTION_VECTOR)
    # SET LOCAL lasts for the search's transaction: the setting the vector query ran with.
    assert session.execute(text("SHOW hnsw.ef_search")).scalar() == "1000"
    assert session.execute(text("SHOW hnsw.iterative_scan")).scalar() == "relaxed_order"


def test_hybrid_search_needs_a_login(viewer: TestClient) -> None:
    viewer.cookies.clear()
    assert viewer.get("/api/search/hybrid", params={"q": "json"}).status_code == 401


def explain(session: Session, statement: Select[Any]) -> str:
    """The plan of the statement, its values sent as parameters as the app sends them."""
    compiled = statement.compile(dialect=session.get_bind().dialect)
    # A vector goes as its text form ("[1.0,0.0,...]"), which Postgres reads as a vector.
    params = {
        name: str(value).replace(" ", "") if isinstance(value, list) else value
        for name, value in compiled.params.items()
    }
    rows = session.connection().exec_driver_sql(f"EXPLAIN {compiled}", params)
    return "\n".join(row[0] for row in rows)


def test_both_lists_can_be_read_from_their_indexes(session: Session) -> None:
    # Which index the full queries use depends on the table's statistics: on an empty table
    # the (page_id, chunker) index looks cheapest. So this checks each list's own condition,
    # which only its index can answer, whatever the table holds.
    session.execute(text("SET LOCAL enable_seqscan = off"))  # a tiny table would be scanned
    keyword = select(Chunk.id).where(Chunk.search.bool_op("@@")(any_term(["'pars'", "'json'"])))
    nearest = select(Chunk.id).order_by(Chunk.embedding.cosine_distance(QUESTION_VECTOR))
    assert "ix_chunks_search" in explain(session, keyword)
    assert "ix_chunks_embedding" in explain(session, nearest.limit(50))
