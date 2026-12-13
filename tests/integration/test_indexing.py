"""Indexing document versions: chunks for both settings, embedded once, newest current."""

import hashlib
import math
import uuid
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from docs_crawler.db.models import EMBED_DIM, Chunk, DocumentEvent, KgEdge, KgEvidence, KgNode
from docs_crawler.db.repository import add_document_event, save_document, upsert_page
from docs_crawler.graph.keys import node_ref
from docs_crawler.graph.store import EdgeMention, store_facts
from docs_crawler.index_pending import pending_documents
from docs_crawler.processing.blocks import Block, HeadingBlock, ParagraphBlock
from docs_crawler.processing.hashing import content_hash
from docs_crawler.processing.schema import CleanDocument, document_id
from docs_crawler.rag.indexing import (
    DocumentNotFoundError,
    IndexDeps,
    IndexResult,
    index_document,
)

pytestmark = pytest.mark.integration


class CountingEmbedder:
    """A stand-in for Qwen: one fixed length-1 vector per text, and a count of texts sent."""

    model = "fake-embedding"
    dimensions = EMBED_DIM

    def __init__(self) -> None:
        self.texts: list[str] = []

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        self.texts.extend(texts)
        return [self._vector(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)

    def _vector(self, text: str) -> list[float]:
        axis = int(hashlib.sha256(text.encode()).hexdigest(), 16) % EMBED_DIM
        raw = [1.0 if i == axis else 0.01 for i in range(EMBED_DIM)]
        norm = math.sqrt(sum(x * x for x in raw))
        return [x / norm for x in raw]


@pytest.fixture
def embedder() -> CountingEmbedder:
    return CountingEmbedder()


@pytest.fixture
def deps(session: Session, embedder: CountingEmbedder) -> IndexDeps:
    factory = sessionmaker(bind=session.connection(), join_transaction_mode="create_savepoint")
    return IndexDeps(factory, embedder)


def blocks(words: str) -> list[Block]:
    return [
        HeadingBlock(heading_path=[], level=1, text="json"),
        ParagraphBlock(heading_path=["json"], text=f"The json module {words}."),
        HeadingBlock(heading_path=["json"], level=2, text="Basic Usage"),
        ParagraphBlock(heading_path=["json", "Basic Usage"], text="json.loads parses a string."),
    ]


def save_version(session: Session, url: str, version: int, words: str) -> uuid.UUID:
    """Store one version of a page with its outbox event, as the crawl pipeline does."""
    page_id = upsert_page(session, site="python_docs", url=url)
    content = blocks(words)
    document = CleanDocument(
        id=document_id(url, version),
        url=url,
        site="python_docs",
        title="json",
        blocks=content,
        content_hash=content_hash("json", content),
        crawled_at=datetime(2026, 12, 9, 12, 0, tzinfo=UTC),
        version=version,
        site_fields={"module": "json"},
    )
    save_document(session, page_id, document)
    add_document_event(session, document.id, "created" if version == 1 else "changed")
    session.flush()
    return document.id


def new_url() -> str:
    return f"https://docs.python.org/3/test/{uuid4().hex}.html"


def chunks_of(session: Session, doc_id: uuid.UUID) -> list[Chunk]:
    session.expire_all()
    query = select(Chunk).where(Chunk.document_id == doc_id).order_by(Chunk.chunker, Chunk.position)
    return list(session.scalars(query))


def test_a_document_is_chunked_both_ways_embedded_and_marked_done(
    session: Session, deps: IndexDeps, embedder: CountingEmbedder
) -> None:
    doc_id = save_version(session, new_url(), 1, "encodes and decodes JSON")

    result = index_document(doc_id, deps)

    chunks = chunks_of(session, doc_id)
    assert {c.chunker for c in chunks} == {"section", "window"}
    assert all(c.embedding is not None and c.is_current for c in chunks)
    assert (result.chunks, result.current) == (len(chunks), True)
    assert result.embedded == len({c.text for c in chunks}) == len(embedder.texts)
    event = session.scalars(select(DocumentEvent).where(DocumentEvent.document_id == doc_id)).one()
    assert event.processed_at is not None


def test_a_second_run_embeds_nothing_and_adds_no_rows(
    session: Session, deps: IndexDeps, embedder: CountingEmbedder
) -> None:
    doc_id = save_version(session, new_url(), 1, "encodes and decodes JSON")
    index_document(doc_id, deps)
    sent = len(embedder.texts)

    again = index_document(doc_id, deps)

    assert again.embedded == 0
    assert len(embedder.texts) == sent
    assert len(chunks_of(session, doc_id)) == again.chunks


def test_the_same_text_on_another_page_is_not_embedded_again(
    session: Session, deps: IndexDeps, embedder: CountingEmbedder
) -> None:
    index_document(save_version(session, new_url(), 1, "is cached by text"), deps)

    # Same title and blocks on another URL: the chunk texts are identical.
    result = index_document(save_version(session, new_url(), 1, "is cached by text"), deps)

    assert result.embedded == 0


def test_a_new_version_retires_the_old_chunks(session: Session, deps: IndexDeps) -> None:
    url = new_url()
    first = save_version(session, url, 1, "encodes JSON")
    index_document(first, deps)
    second = save_version(session, url, 2, "encodes and decodes JSON")

    index_document(second, deps)

    assert {c.is_current for c in chunks_of(session, first)} == {False}
    assert {c.is_current for c in chunks_of(session, second)} == {True}


def section_chunk(session: Session, doc_id: uuid.UUID) -> Chunk:
    return next(c for c in chunks_of(session, doc_id) if c.chunker == "section")


def deprecated(name: str) -> EdgeMention:
    """`name` DEPRECATED_IN Python 3.12, as an extraction would store it."""
    return EdgeMention(
        "DEPRECATED_IN",
        node_ref("Function", name, "python"),
        node_ref("Version", "3.12", "python"),
        "Deprecated since version 3.12.",
        strength=9,
    )


def graph_node(session: Session, key: str) -> KgNode | None:
    return session.scalar(select(KgNode).where(KgNode.type == "Function", KgNode.key == key))


def deprecated_proofs(session: Session, key: str) -> list[int]:
    """Evidence counts of the DEPRECATED_IN edges from the Function `key`."""
    found = graph_node(session, key)
    if found is None:
        return []
    return list(
        session.scalars(
            select(func.count(KgEvidence.id))
            .select_from(KgEdge)
            .outerjoin(KgEvidence, KgEvidence.edge_id == KgEdge.id)
            .where(KgEdge.type == "DEPRECATED_IN", KgEdge.src_id == found.id)
            .group_by(KgEdge.id)
        )
    )


def test_a_new_version_drops_the_facts_only_its_old_version_stated(
    session: Session, deps: IndexDeps
) -> None:
    url, module = new_url(), f"m{uuid4().hex[:12]}"
    only_here, also_elsewhere = f"{module}.old_api", f"{module}.shared_api"
    first = save_version(session, url, 1, "has a deprecated function")
    index_document(first, deps)
    store_facts(session, section_chunk(session, first), [], [deprecated(only_here)])
    store_facts(session, section_chunk(session, first), [], [deprecated(also_elsewhere)])
    other = save_version(session, new_url(), 1, "names the shared function")
    index_document(other, deps)
    store_facts(session, section_chunk(session, other), [], [deprecated(also_elsewhere)])

    second = save_version(session, url, 2, "no longer deprecates anything")
    index_document(second, deps)
    session.expire_all()

    old_chunks = [c.id for c in chunks_of(session, first)]
    assert session.scalar(select(func.count()).where(KgEvidence.chunk_id.in_(old_chunks))) == 0
    assert graph_node(session, f"python:{only_here}") is None  # its node and edge are gone
    assert deprecated_proofs(session, f"python:{also_elsewhere}") == [1]  # the other page's


def test_a_current_version_sends_its_section_chunks_to_extract(
    session: Session, deps: IndexDeps
) -> None:
    sent: list[tuple[int, str]] = []
    deps = replace(deps, send_extract=lambda chunk_id, url: sent.append((chunk_id, url)))
    url = new_url()
    first = save_version(session, url, 1, "encodes JSON")
    second = save_version(session, url, 2, "encodes and decodes JSON")

    index_document(second, deps)
    index_document(first, deps)  # replaced already: nothing to extract

    sections = [c for c in chunks_of(session, second) if c.chunker == "section"]
    assert sorted(sent) == sorted((c.id, url) for c in sections)


def test_a_version_already_replaced_is_skipped_without_embedding(
    session: Session, deps: IndexDeps, embedder: CountingEmbedder
) -> None:
    url = new_url()
    first = save_version(session, url, 1, "encodes JSON")
    second = save_version(session, url, 2, "encodes and decodes JSON")
    index_document(second, deps)
    sent = len(embedder.texts)

    late = index_document(first, deps)

    assert late == IndexResult(chunks=0, embedded=0, current=False)
    assert (chunks_of(session, first), len(embedder.texts)) == ([], sent)
    assert {c.is_current for c in chunks_of(session, second)} == {True}
    assert first not in dict(pending_documents(session, ["python_docs"], limit=None))


def test_an_unknown_document_is_reported(deps: IndexDeps) -> None:
    with pytest.raises(DocumentNotFoundError):
        index_document(uuid4(), deps)


def test_pending_lists_only_versions_not_indexed_yet_oldest_first(
    session: Session, deps: IndexDeps
) -> None:
    url, other_url = new_url(), new_url()
    done = save_version(session, url, 1, "encodes JSON")
    index_document(done, deps)
    older = save_version(session, url, 2, "encodes and decodes JSON")
    newer = save_version(session, other_url, 1, "is pending")

    pending = dict(pending_documents(session, ["python_docs"], limit=None))

    assert done not in pending
    assert (pending[older], pending[newer]) == (url, other_url)
    assert list(pending).index(older) < list(pending).index(newer)
    assert len(pending_documents(session, ["python_docs"], limit=1)) == 1
    assert newer not in dict(pending_documents(session, ["mdn"], limit=None))
