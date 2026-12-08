"""The Phase 2 tables (migration 0006): chunks, the embedding cache and model calls."""

import hashlib
import math
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from docs_crawler.db.models import EMBED_DIM, Chunk, EmbeddingCache, ModelCall
from docs_crawler.db.repository import save_document, upsert_page
from docs_crawler.processing.blocks import Block, ParagraphBlock
from docs_crawler.processing.hashing import content_hash
from docs_crawler.processing.schema import CleanDocument, document_id

pytestmark = pytest.mark.integration


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def unique_url() -> str:
    """A URL no other test, and no real crawl, will ever use."""
    return f"https://docs.python.org/3/test/{uuid4().hex}.html"


def make_document(url: str, words: str) -> CleanDocument:
    blocks: list[Block] = [ParagraphBlock(heading_path=["json"], text=words)]
    return CleanDocument(
        id=document_id(url, 1),
        url=url,
        site="python_docs",
        title="json",
        blocks=blocks,
        content_hash=content_hash("json", blocks),
        crawled_at=datetime(2026, 12, 8, 12, 0, tzinfo=UTC),
        version=1,
        site_fields={"module": "json"},
    )


def unit_vector(seed: int) -> list[float]:
    """A length-1 vector that points mostly along axis `seed`."""
    raw = [1.0 if i == seed else 0.01 for i in range(EMBED_DIM)]
    norm = math.sqrt(sum(x * x for x in raw))
    return [x / norm for x in raw]


def chunk_row(session: Session, position: int, words: str) -> dict[str, Any]:
    """Column values for a chunk of a freshly saved document."""
    url = unique_url()
    page_id = upsert_page(session, site="python_docs", url=url)
    document = make_document(url, words)
    save_document(session, page_id, document)
    return {
        "document_id": document.id,
        "page_id": page_id,
        "version": 1,
        "site": "python_docs",
        "url": url,
        "chunker": "section",
        "position": position,
        "heading_path": ["json", "Basic Usage"],
        "text": words,
        "text_hash": sha256(words),
        "token_estimate": 12,
    }


def insert_chunk(session: Session, row: dict[str, Any]) -> bool:
    """Insert like the indexing job will: a re-run job's copy is dropped."""
    inserted = session.execute(
        insert(Chunk).values(**row).on_conflict_do_nothing().returning(Chunk.id)
    ).scalar_one_or_none()
    return inserted is not None


def test_the_same_chunk_inserted_twice_is_one_row(session: Session) -> None:
    row = chunk_row(session, 0, "json.loads deserializes a JSON document.")

    assert insert_chunk(session, row) is True
    assert insert_chunk(session, row) is False  # the re-run job

    count = select(func.count()).select_from(Chunk).where(Chunk.document_id == row["document_id"])
    assert session.execute(count).scalar_one() == 1


def test_a_new_chunk_is_current_and_not_yet_embedded(session: Session) -> None:
    row = chunk_row(session, 0, "json.dumps serializes an object.")
    insert_chunk(session, row)

    chunk = session.execute(select(Chunk).where(Chunk.text_hash == row["text_hash"])).scalar_one()
    assert (chunk.is_current, chunk.embedding) == (True, None)


def test_chunk_text_is_searchable_by_stemmed_words(session: Session) -> None:
    row = chunk_row(session, 0, "The decoder raises JSONDecodeError on invalid documents.")
    insert_chunk(session, row)

    query = select(Chunk.id).where(
        Chunk.search.bool_op("@@")(func.websearch_to_tsquery("english", "raise document"))
    )
    assert session.execute(query.where(Chunk.text_hash == row["text_hash"])).first() is not None


def test_nearest_chunk_by_cosine_distance_comes_first(session: Session) -> None:
    near = chunk_row(session, 0, "Near the question.")
    far = chunk_row(session, 0, "Far from the question.")
    near["embedding"], far["embedding"] = unit_vector(0), unit_vector(1)
    insert_chunk(session, near)
    insert_chunk(session, far)

    distance = Chunk.embedding.cosine_distance(unit_vector(0))
    ids = {near["text_hash"], far["text_hash"]}
    query = select(Chunk.text_hash).where(Chunk.text_hash.in_(ids)).order_by(distance)
    assert session.execute(query).scalars().all() == [near["text_hash"], far["text_hash"]]


def test_vector_search_can_use_the_hnsw_index(session: Session) -> None:
    session.execute(text("SET LOCAL enable_seqscan = off"))  # the test table is tiny
    question = "[" + ",".join(["0.1"] * EMBED_DIM) + "]"
    plan = session.execute(
        text(f"EXPLAIN SELECT id FROM chunks ORDER BY embedding <=> '{question}' LIMIT 5")
    ).scalars()
    assert "ix_chunks_embedding" in " ".join(plan)


def test_an_embedding_with_the_wrong_size_is_refused(session: Session) -> None:
    row = chunk_row(session, 0, "Wrong size.")
    row["embedding"] = [0.5] * (EMBED_DIM - 1)
    with pytest.raises(DataError, match="expected 768 dimensions"), session.begin_nested():
        insert_chunk(session, row)


def test_the_embedding_cache_keeps_one_row_per_text_model_and_size(session: Session) -> None:
    key = {"text_hash": sha256(unique_url()), "model": "text-embedding-v4", "dimensions": 768}
    for _ in range(2):
        session.execute(
            insert(EmbeddingCache).values(**key, embedding=unit_vector(3)).on_conflict_do_nothing()
        )
    stored = session.execute(
        select(EmbeddingCache).where(EmbeddingCache.text_hash == key["text_hash"])
    ).scalars()
    assert len(list(stored)) == 1


def test_a_model_call_keeps_its_exact_cost(session: Session) -> None:
    call = ModelCall(
        purpose="extract",
        model="qwen3.8-flash",
        input_tokens=1500,
        output_tokens=300,
        cached_tokens=0,
        cost_usd=Decimal("0.00036600"),
        duration_ms=850,
    )
    session.add(call)
    session.flush()
    session.refresh(call)
    assert call.cost_usd == Decimal("0.00036600")


def test_a_model_call_with_an_unknown_purpose_is_refused(session: Session) -> None:
    session.add(
        ModelCall(
            purpose="chat",
            model="qwen3.8-flash",
            input_tokens=1,
            output_tokens=1,
            cost_usd=Decimal(0),
            duration_ms=1,
        )
    )
    with pytest.raises(IntegrityError, match="ck_model_calls_purpose"):
        session.flush()
