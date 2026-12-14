"""Hybrid search over chunks: keyword matches and nearest vectors, fused by their ranks.

- keyword: the top 50 current chunks by full-text match (`chunks.search`, GIN index). A
  chunk needs only one of the question's words: a question in plain words ("how do I
  read a JSON file into a dict") rarely has all its words in one chunk, so requiring
  them all, as the page search does, finds almost nothing. Chunks are ranked by the
  words they hold, each weighted by how rare it is (BM25's inverse document frequency):
  Postgres's own ts_rank counts every word alike, so pages full of "python" outranked
  the one chunk with "asyncio.gather";
- vector: the top 50 by cosine distance to the question's embedding (HNSW index, searched
  wide enough to find the truly nearest, see SEARCH_WIDTH);
- the two lists are fused with reciprocal rank fusion (RRF): each list adds 1 / (60 + rank)
  to a chunk's score. RRF uses only the ranks, so the two lists' scores, which are on
  different scales (ts_rank and cosine distance), are never compared.

Every hit has its cosine distance when the question has a vector, even a hit only the
keyword list found: the fused score only orders hits, while the distance says how close a
hit is to the question, which the cited answers use to refuse.
"""

import json
import math
import operator
import time
import uuid
from collections import defaultdict
from collections.abc import Callable, Sequence
from functools import reduce
from typing import Any, Final

from pydantic import BaseModel, Field
from redis import Redis
from sqlalchemy import ColumnElement, Select, Text, case, cast, func, literal, null, select, text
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
# How many candidates the HNSW search keeps while it walks the graph (default 40,
# pgvector's maximum 1000). At 40 the search skipped some of the truly nearest chunks
# (top-5 recall 0.8 on a real question, top-50 recall 0.72 with a site filter); at 1000
# it found all of them in every test, for ~0.1 s per search. An exact scan finds them
# too but takes up to 0.3 s, and slows down as pages are added; the index does not.
SEARCH_WIDTH: Final = "SET LOCAL hnsw.ef_search = 1000"
# How long a process keeps the number of chunks holding a word: counting a common word
# reads every chunk (~0.2 s), and the numbers change only when pages are indexed.
TERM_COUNT_SECONDS: Final = 600.0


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
    key = query_cache_key(embedder.model, embedder.dimensions, question)
    cached = cached_query_vector(redis, key)
    if cached is not None:
        return cached
    vector = embedder.embed_query(" ".join(question.split()))
    redis.set(key, json.dumps(vector), ex=QUERY_CACHE_SECONDS)
    return vector


def query_cache_key(model: str, dimensions: int, question: str) -> str:
    """Where a question's vector is cached; questions differing only in spaces share it."""
    return f"query-embedding:{model}:{dimensions}:{text_hash(' '.join(question.split()))}"


def cached_query_vector(redis: Redis, key: str) -> list[float] | None:
    cached = redis.get(key)
    if cached is None:
        return None
    vector: list[float] = json.loads(str(cached))
    return vector


def _searchable(statement: Select[Any], site: Site | None, chunker: Chunker) -> Select[Any]:
    statement = statement.where(Chunk.is_current, Chunk.chunker == chunker)
    return statement if site is None else statement.where(Chunk.site == site)


def _keyword_statement(
    weights: dict[str, float], site: Site | None, chunker: Chunker
) -> Select[Any]:
    """The ids of the top keyword matches, best first: by the summed weight of the
    question's words they hold, then by ts_rank (how often they hold them)."""
    query = any_term(list(weights))
    held = [
        case((Chunk.search.bool_op("@@")(_term(term)), weight), else_=0.0)
        for term, weight in weights.items()
    ]
    statement = (
        select(Chunk.id)
        .where(Chunk.search.bool_op("@@")(query))
        .order_by(
            reduce(operator.add, held).desc(),
            func.ts_rank(Chunk.search, query).desc(),
            Chunk.id,
        )
        .limit(CANDIDATES)
    )
    return _searchable(statement, site, chunker)


def any_term(terms: Sequence[str]) -> ColumnElement[Any]:
    """A tsquery matching a chunk that holds any of the terms."""
    return cast(literal(" | ".join(terms)), TSQUERY)


def question_terms(session: Session, question: str) -> list[str]:
    """The question's words as tsquery terms: stemmed, quoted, without stop words.

    `plainto_tsquery` gives them joined with & (`'read' & 'json'`), each quoted by
    Postgres itself, so each piece can be read back as a tsquery of one word.
    """
    joined = session.scalar(select(cast(func.plainto_tsquery(LANGUAGE, question), Text)))
    return list(dict.fromkeys(term for term in (joined or "").split(" & ") if term))


def idf(chunks: int, holding: int) -> float:
    """BM25's inverse document frequency: near 0 for a word in every chunk, high for a
    rare one."""
    holding = min(holding, chunks)  # counts kept from different moments may disagree
    return math.log(1 + (chunks - holding + 0.5) / (holding + 0.5))


class TermCounts:
    """How many searchable chunks hold each term, kept for a while in this process."""

    _ALL = ""  # the key of the number of searchable chunks; no term is empty

    def __init__(
        self, seconds: float = TERM_COUNT_SECONDS, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._seconds = seconds
        self._clock = clock
        self._kept: dict[tuple[str, str, str], tuple[float, int]] = {}

    def weights(
        self, session: Session, terms: Sequence[str], site: Site | None, chunker: Chunker
    ) -> dict[str, float]:
        """Each term's idf among the searchable chunks (current, this chunker and site)."""
        now = self._clock()
        scope = (chunker, site or "")
        counts = {
            term: kept[1]
            for term in [self._ALL, *terms]
            if (kept := self._kept.get((*scope, term))) is not None and kept[0] > now
        }
        missing = [term for term in terms if term not in counts]
        if missing or self._ALL not in counts:
            row = session.execute(_count_statement(missing, site, chunker)).one()
            for term, count in zip([self._ALL, *missing], row, strict=True):
                counts[term] = count
                self._kept[(*scope, term)] = (now + self._seconds, count)
        return {term: idf(counts[self._ALL], counts[term]) for term in terms}

    def forget(self) -> None:
        self._kept.clear()


TERM_COUNTS: Final = TermCounts()


def _count_statement(terms: Sequence[str], site: Site | None, chunker: Chunker) -> Select[Any]:
    """The number of searchable chunks, then of those holding each term, in one scan."""
    columns: list[ColumnElement[Any]] = [func.count()]
    columns += [func.count().filter(Chunk.search.bool_op("@@")(_term(term))) for term in terms]
    return _searchable(select(*columns).select_from(Chunk), site, chunker)


def _term(term: str) -> ColumnElement[Any]:
    return cast(literal(term), TSQUERY)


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
    terms = question_terms(session, question)
    if not terms:  # only stop words
        return []
    weights = TERM_COUNTS.weights(session, terms, site, chunker)
    return list(session.scalars(_keyword_statement(weights, site, chunker)))


def _vector_ranking(
    session: Session, vector: list[float], site: Site | None, chunker: Chunker
) -> list[int]:
    # The HNSW index finds the nearest vectors first and the filters (current, chunker,
    # site) drop rows only afterwards, so a plain index scan can return far fewer than 50.
    # An iterative scan keeps searching until 50 rows pass the filters; "relaxed" order
    # may swap close neighbours, so the rows are sorted again below.
    session.execute(text(ITERATIVE_SCAN))
    session.execute(text(SEARCH_WIDTH))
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
