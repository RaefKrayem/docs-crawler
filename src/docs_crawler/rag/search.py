"""Hybrid search over chunks: keyword matches and nearest vectors, fused by their ranks.

- keyword: the top 50 current chunks by full-text match (`chunks.search`, GIN index). A
  chunk needs only one of the question's words, and more of them rank it higher: a
  question in plain words ("how do I read a JSON file into a dict") rarely has all its
  words in one chunk, so requiring them all, as the page search does, finds almost nothing;
- vector: the top 50 by cosine distance to the question's embedding (HNSW index);
- the two lists are fused with reciprocal rank fusion (RRF): each list adds 1 / (60 + rank)
  to a chunk's score. RRF uses only the ranks, so the two lists' scores, which are on
  different scales (ts_rank and cosine distance), are never compared.

Every hit has its cosine distance when the question has a vector, even a hit only the
keyword list found: the fused score only orders hits, while the distance says how close a
hit is to the question, which the cited answers use to refuse.
"""

import json
import uuid
from collections import defaultdict
from collections.abc import Sequence
from typing import Any, Final

from pydantic import BaseModel, Field
from redis import Redis
from sqlalchemy import ColumnElement, Select, Text, cast, func, null, select, text
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.orm import Session

from docs_crawler.db.models import Chunk, Chunker
from docs_crawler.llm.interface import Embedder
from docs_crawler.processing.clean import Site
from docs_crawler.rag.indexing import text_hash

CANDIDATES: Final = 50  # taken from each list before fusing
RRF_K: Final = 60  # the usual constant: a lower one lets the top few ranks dominate
LANGUAGE: Final = "english"  # the text search configuration of `chunks.search`
QUERY_CACHE_SECONDS: Final = 30 * 24 * 3600
ITERATIVE_SCAN: Final = "SET LOCAL hnsw.iterative_scan = relaxed_order"


class HybridHit(BaseModel):
    chunk_id: int
    document_id: uuid.UUID
    url: str
    site: Site
    chunker: Chunker
    heading_path: list[str]
    text: str
    keyword_rank: int | None = Field(description="Place among the top 50 keyword matches")
    vector_rank: int | None = Field(description="Place among the 50 nearest vectors")
    score: float = Field(description="RRF score: 1 / (60 + rank), summed over both lists")
    distance: float | None = Field(
        description="Cosine distance to the question (0 = same meaning, up to 2); null "
        "without a question vector or when the chunk is not embedded yet"
    )


def fuse(*rankings: Sequence[int]) -> list[tuple[int, float]]:
    """Reciprocal rank fusion: the chunk ids from best to worst, with their scores."""
    scores: dict[int, float] = defaultdict(float)
    for ranking in rankings:
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] += 1 / (RRF_K + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def hybrid_search(
    session: Session,
    question: str,
    vector: list[float] | None,
    *,
    site: Site | None = None,
    chunker: Chunker = "section",
    limit: int = 10,
) -> list[HybridHit]:
    """The best `limit` current chunks; keyword matches alone when `vector` is None."""
    keyword = _keyword_ranking(session, question, site, chunker)
    nearest = [] if vector is None else _vector_ranking(session, vector, site, chunker)
    fused = fuse(keyword, nearest)[:limit]
    keyword_ranks = {chunk_id: rank for rank, chunk_id in enumerate(keyword, start=1)}
    vector_ranks = {chunk_id: rank for rank, chunk_id in enumerate(nearest, start=1)}
    rows = _load(session, [chunk_id for chunk_id, _ in fused], vector)
    return [
        HybridHit.model_validate(
            {
                **rows[chunk_id],
                "keyword_rank": keyword_ranks.get(chunk_id),
                "vector_rank": vector_ranks.get(chunk_id),
                "score": score,
            }
        )
        for chunk_id, score in fused
    ]


def query_vector(redis: Redis, embedder: Embedder, question: str) -> list[float]:
    """The question's embedding, from Redis if the same question was embedded before.

    Raises ModelCallError when the model is not reachable and the vector is not cached.
    """
    question = " ".join(question.split())
    key = f"query-embedding:{embedder.model}:{embedder.dimensions}:{text_hash(question)}"
    cached = redis.get(key)
    if cached is not None:
        vector: list[float] = json.loads(str(cached))
        return vector
    vector = embedder.embed_query(question)
    redis.set(key, json.dumps(vector), ex=QUERY_CACHE_SECONDS)
    return vector


def _searchable(statement: Select[Any], site: Site | None, chunker: Chunker) -> Select[Any]:
    statement = statement.where(Chunk.is_current, Chunk.chunker == chunker)
    return statement if site is None else statement.where(Chunk.site == site)


def _keyword_statement(question: str, site: Site | None, chunker: Chunker) -> Select[Any]:
    """The ids of the top keyword matches, best first."""
    query = any_word(question)
    statement = (
        select(Chunk.id)
        .where(Chunk.search.bool_op("@@")(query))
        .order_by(func.ts_rank(Chunk.search, query).desc(), Chunk.id)
        .limit(CANDIDATES)
    )
    return _searchable(statement, site, chunker)


def any_word(question: str) -> ColumnElement[Any]:
    """A tsquery matching any of the question's words (stemmed, without stop words).

    `plainto_tsquery` joins the words with & (all of them); its text form, e.g.
    `'read' & 'json'`, becomes `'read' | 'json'`. The words are already stemmed and
    quoted, so the text is read back as a tsquery without a text search configuration.
    """
    all_words = cast(func.plainto_tsquery(LANGUAGE, question), Text)
    return cast(func.replace(all_words, " & ", " | "), TSQUERY)


def _vector_statement(vector: list[float], site: Site | None, chunker: Chunker) -> Select[Any]:
    """The ids and cosine distances of the nearest vectors."""
    distance = Chunk.embedding.cosine_distance(vector)
    statement = (
        select(Chunk.id, distance.label("distance"))
        .where(Chunk.embedding.is_not(None))
        .order_by(distance)
        .limit(CANDIDATES)
    )
    return _searchable(statement, site, chunker)


def _keyword_ranking(
    session: Session, question: str, site: Site | None, chunker: Chunker
) -> list[int]:
    return list(session.scalars(_keyword_statement(question, site, chunker)))


def _vector_ranking(
    session: Session, vector: list[float], site: Site | None, chunker: Chunker
) -> list[int]:
    # The HNSW index finds the nearest vectors first and the filters (current, chunker,
    # site) drop rows only afterwards, so a plain index scan can return far fewer than 50.
    # An iterative scan keeps searching until 50 rows pass the filters; "relaxed" order
    # may swap close neighbours, so the rows are sorted again below.
    session.execute(text(ITERATIVE_SCAN))
    rows = session.execute(_vector_statement(vector, site, chunker)).all()
    return [row.id for row in sorted(rows, key=lambda row: (row.distance, row.id))]


def _load(
    session: Session, chunk_ids: list[int], vector: list[float] | None
) -> dict[int, dict[str, Any]]:
    distance: ColumnElement[Any] = (
        null() if vector is None else Chunk.embedding.cosine_distance(vector)
    )
    statement = select(
        Chunk.id.label("chunk_id"),
        Chunk.document_id,
        Chunk.url,
        Chunk.site,
        Chunk.chunker,
        Chunk.heading_path,
        Chunk.text,
        distance.label("distance"),
    ).where(Chunk.id.in_(chunk_ids))
    return {row.chunk_id: dict(row._mapping) for row in session.execute(statement)}
