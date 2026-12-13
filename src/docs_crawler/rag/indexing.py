"""Index one document version: cut it into chunks, embed them, store them.

Safe to run twice, and in any order across versions:

- chunks are unique per (document, setting, position), so a second run adds nothing;
- a text is embedded once per model: new vectors go to `embedding_cache` in their own
  transaction, before the chunks, so a job that dies after paying never pays again;
- only the page's newest version is searched. A version already replaced when its job
  runs is skipped: it can never be current again, so embedding it would only cost money
  (its content stays in `documents`). If a newer version arrives while a job embeds, the
  job still stores its chunks, as not current.

When the version becomes current, the same transaction removes the facts of the page's
older versions from the knowledge graph (graph/updates.py); after the commit, the new
version's section chunks are sent to be extracted, if `send_extract` is set.
"""

import hashlib
import logging
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import TypeAdapter
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from docs_crawler.db.models import (
    CHUNKERS,
    Chunk,
    Document,
    DocumentEvent,
    EmbeddingCache,
    ModelJobKind,
    Page,
)
from docs_crawler.graph.extraction import EXTRACTED_CHUNKER, is_index_page
from docs_crawler.graph.updates import drop_old_version_facts
from docs_crawler.llm.interface import Embedder
from docs_crawler.llm.jobs import ModelJob
from docs_crawler.processing.blocks import Block
from docs_crawler.processing.clean import Site
from docs_crawler.rag.chunking import ChunkText, chunk_document

INDEX_TASK = "docs_crawler.index_document"
INDEX_KIND: ModelJobKind = "index"
logger = logging.getLogger(__name__)

_BLOCKS = TypeAdapter(list[Block])


class DocumentNotFoundError(LookupError):
    """The job names a document that is not in the database."""


@dataclass(frozen=True)
class IndexDeps:
    session_factory: sessionmaker[Session]
    embedder: Embedder
    # Queues the extract job of a chunk (id, URL); None: the graph is not updated.
    send_extract: Callable[[int, str], None] | None = None


@dataclass(frozen=True)
class IndexResult:
    chunks: int  # chunks of this version, both settings
    embedded: int  # texts sent to the model (0 when all were cached)
    current: bool  # False when a newer version of the page exists (then nothing is embedded)


@dataclass(frozen=True)
class _Source:
    document_id: uuid.UUID
    page_id: int
    version: int
    site: Site
    url: str
    chunks: list[tuple[str, ChunkText]]  # (setting, chunk)


def index_job(document_id: uuid.UUID | str, url: str, attempt: int = 0) -> ModelJob:
    """The queue message that indexes one document version."""
    return ModelJob(
        task=INDEX_TASK,
        kind=INDEX_KIND,
        key=f"document:{document_id}",
        url=url,
        args={"document_id": str(document_id), "url": url},
        attempt=attempt,
    )


def index_document(document_id: uuid.UUID, deps: IndexDeps) -> IndexResult:
    """Chunk, embed and store one document version (see the module docstring)."""
    with deps.session_factory.begin() as session:
        source = _load(session, document_id)
        if not _is_newest_version(session, source.page_id, source.version):
            _mark_processed(session, document_id)
            logger.info("document %s v%s: replaced already, skipped", document_id, source.version)
            return IndexResult(chunks=0, embedded=0, current=False)
        texts = sorted({text_hash(chunk.text): chunk.text for _, chunk in source.chunks}.items())
        cached = _cached_vectors(session, deps.embedder, [h for h, _ in texts])

    missing = [(h, text) for h, text in texts if h not in cached]
    if missing:
        vectors = deps.embedder.embed_documents([text for _, text in missing])
        new = dict(zip([h for h, _ in missing], vectors, strict=True))
        with deps.session_factory.begin() as session:
            _cache_vectors(session, deps.embedder, new)
        cached |= new

    with deps.session_factory.begin() as session:
        current = _is_newest_version(session, source.page_id, source.version)
        if source.chunks:  # a page of empty headings has none
            _store_chunks(session, source, cached, current=current)
        if current:
            _retire_older_chunks(session, source.page_id, source.version)
            dropped = drop_old_version_facts(session, source.page_id, source.version)
            if dropped.evidence:
                logger.info(
                    "document %s v%s: dropped %s old proofs, %s edges and %s nodes",
                    document_id,
                    source.version,
                    dropped.evidence,
                    dropped.edges,
                    dropped.nodes,
                )
        _mark_processed(session, document_id)
    logger.info(
        "document %s v%s: %s chunks, %s texts embedded, %s",
        document_id,
        source.version,
        len(source.chunks),
        len(missing),
        "current" if current else "replaced while indexing",
    )
    if current:
        _send_to_extract(document_id, deps)
    return IndexResult(chunks=len(source.chunks), embedded=len(missing), current=current)


def _send_to_extract(document_id: uuid.UUID, deps: IndexDeps) -> None:
    """Queue the version's section chunks not extracted yet (index pages have no facts)."""
    if deps.send_extract is None:
        return
    with deps.session_factory() as session:
        chunks = session.execute(
            select(Chunk.id, Chunk.url)
            .where(
                Chunk.document_id == document_id,
                Chunk.chunker == EXTRACTED_CHUNKER,
                Chunk.is_current,
                Chunk.extracted_at.is_(None),
            )
            .order_by(Chunk.position)
        ).all()
    for chunk_id, url in chunks:
        if not is_index_page(url):
            deps.send_extract(chunk_id, url)


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _load(session: Session, document_id: uuid.UUID) -> _Source:
    row = session.execute(
        select(Document, Page)
        .join(Page, Page.id == Document.page_id)
        .where(Document.id == document_id)
    ).one_or_none()
    if row is None:
        raise DocumentNotFoundError(f"there is no document {document_id}")
    document, page = row
    site: Site = _site(page.site)
    blocks = _BLOCKS.validate_python(document.blocks)
    chunks = [
        (chunker, chunk)
        for chunker in CHUNKERS
        for chunk in chunk_document(document.title, site, blocks, chunker)
    ]
    return _Source(document.id, page.id, document.version, site, page.url, chunks)


def _site(value: str) -> Site:
    return TypeAdapter(Site).validate_python(value)


def _cached_vectors(
    session: Session, embedder: Embedder, hashes: Sequence[str]
) -> dict[str, list[float]]:
    rows = session.execute(
        select(EmbeddingCache.text_hash, EmbeddingCache.embedding).where(
            EmbeddingCache.text_hash.in_(hashes),
            EmbeddingCache.model == embedder.model,
            EmbeddingCache.dimensions == embedder.dimensions,
        )
    )
    return {text_hash: list(vector) for text_hash, vector in rows}


def _cache_vectors(session: Session, embedder: Embedder, vectors: dict[str, list[float]]) -> None:
    session.execute(
        insert(EmbeddingCache)
        .values(
            [
                {
                    "text_hash": h,
                    "model": embedder.model,
                    "dimensions": embedder.dimensions,
                    "embedding": vector,
                }
                for h, vector in vectors.items()
            ]
        )
        .on_conflict_do_nothing()
    )


def _is_newest_version(session: Session, page_id: int, version: int) -> bool:
    newest = session.scalar(select(func.max(Document.version)).where(Document.page_id == page_id))
    return newest == version


def _store_chunks(
    session: Session, source: _Source, vectors: dict[str, list[float]], *, current: bool
) -> None:
    session.execute(
        insert(Chunk)
        .values(
            [
                {
                    "document_id": source.document_id,
                    "page_id": source.page_id,
                    "version": source.version,
                    "site": source.site,
                    "url": source.url,
                    "chunker": chunker,
                    "position": chunk.position,
                    "heading_path": chunk.heading_path,
                    "text": chunk.text,
                    "text_hash": text_hash(chunk.text),
                    "token_estimate": chunk.token_estimate,
                    "embedding": vectors[text_hash(chunk.text)],
                    "is_current": current,
                }
                for chunker, chunk in source.chunks
            ]
        )
        .on_conflict_do_nothing(index_elements=["document_id", "chunker", "position"])
    )


def _retire_older_chunks(session: Session, page_id: int, version: int) -> None:
    """Older versions' chunks stay stored, like the versions, but search skips them."""
    session.execute(
        update(Chunk)
        .where(Chunk.page_id == page_id, Chunk.version < version, Chunk.is_current)
        .values(is_current=False)
    )


def _mark_processed(session: Session, document_id: uuid.UUID) -> None:
    session.execute(
        update(DocumentEvent)
        .where(DocumentEvent.document_id == document_id, DocumentEvent.processed_at.is_(None))
        .values(processed_at=datetime.now(UTC))
    )
