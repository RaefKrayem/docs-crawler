"""Full-text search over each page's latest version, with highlighted snippets, and hybrid
search over the chunks (`rag.search`), which the cited answers build on.

It uses Postgres full-text search on the `documents.search` column (title weighted above
the body, GIN index): words are matched by their stem ("serializing" finds "serialize"),
the query reads like a web search ("json -encoder", "\"exact phrase\""), and results are
ranked. A `LIKE '%word%'` scan would match none of that and read every row.
"""

import logging
import uuid
from html import escape
from typing import Annotated, Final

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, select

from docs_crawler.api.deps import QueryEmbedderDep, SessionDep, UserDep
from docs_crawler.api.queries import latest_versions
from docs_crawler.db.models import Chunker, Document, Page
from docs_crawler.processing.clean import Site
from docs_crawler.rag.query_embedding import QueuedQueryEmbedder
from docs_crawler.rag.search import CANDIDATES, HybridHit, hybrid_search

logger = logging.getLogger(__name__)

router = APIRouter(tags=["search"])

LANGUAGE: Final = "english"
# ts_headline marks matches with these; they never occur in page text, so the snippet can
# be HTML-escaped first and only then given its <mark> tags: page text cannot inject HTML.
START, STOP = "\x02", "\x03"
SNIPPET_OPTIONS: Final = (
    f"StartSel={START}, StopSel={STOP}, MaxFragments=2, MaxWords=30, MinWords=12, "
    'FragmentDelimiter=" … "'
)
TITLE_OPTIONS: Final = f"StartSel={START}, StopSel={STOP}, HighlightAll=true"


class Hit(BaseModel):
    id: uuid.UUID
    url: str
    site: Site
    title: str
    title_html: str = Field(description="The title, HTML-escaped, matches in <mark>")
    snippet_html: str = Field(description="Matching passages, HTML-escaped, matches in <mark>")
    rank: float


class SearchResults(BaseModel):
    query: str
    hits: list[Hit]


@router.get("/search", summary="Search the latest version of every page")
def search(
    session: SessionDep,
    user: UserDep,
    q: Annotated[str, Query(min_length=1, max_length=200, examples=["json encoder"])],
    site: Site | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> SearchResults:
    query = func.websearch_to_tsquery(LANGUAGE, q)
    rank = func.ts_rank(Document.search, query)
    latest = latest_versions()
    statement = (
        select(
            Document.id,
            Page.url,
            Page.site,
            Document.title,
            func.ts_headline(LANGUAGE, Document.title, query, TITLE_OPTIONS).label("title_marked"),
            func.ts_headline(LANGUAGE, Document.body_text, query, SNIPPET_OPTIONS).label("snippet"),
            rank.label("rank"),
        )
        .join(
            latest, and_(Document.page_id == latest.c.page_id, Document.version == latest.c.version)
        )
        .join(Page, Page.id == Document.page_id)
        .where(Document.search.bool_op("@@")(query))
        .order_by(rank.desc(), Page.url)
        .limit(limit)
    )
    if site is not None:
        statement = statement.where(Page.site == site)
    return SearchResults(
        query=q,
        hits=[
            Hit.model_validate(
                {
                    "id": row.id,
                    "url": row.url,
                    "site": row.site,
                    "title": row.title,
                    "title_html": marked(row.title_marked),
                    "snippet_html": marked(" ".join(row.snippet.split())),  # one line
                    "rank": row.rank,
                }
            )
            for row in session.execute(statement)
        ],
    )


def marked(text: str) -> str:
    """Escape the text for HTML, then turn the match markers into <mark> tags."""
    return escape(text).replace(START, "<mark>").replace(STOP, "</mark>")


# --- hybrid search over chunks ---


class HybridResults(BaseModel):
    query: str
    vector: bool = Field(description="False when the question could not be embedded")
    vector_error: str | None = Field(description="Why there is no vector search, if so")
    hits: list[HybridHit]


@router.get("/search/hybrid", summary="Search chunks by their words and their meaning")
def hybrid(
    session: SessionDep,
    user: UserDep,
    embedder: QueryEmbedderDep,
    q: Annotated[str, Query(min_length=1, max_length=500, examples=["parse json to dict"])],
    site: Site | None = None,
    chunker: Chunker = "section",
    limit: Annotated[int, Query(ge=1, le=CANDIDATES)] = 10,
) -> HybridResults:
    """The current chunks that best match `q`: the top 50 keyword matches and the 50 nearest
    vectors, fused by reciprocal rank fusion (k = 60). Each hit has both ranks, the fused
    score and its cosine distance to the question.

    A model worker embeds the question (a new one; repeated questions come from a cache),
    and the search waits for it at most 10 s. If the question cannot be embedded in time
    (no API key, the model is down or busy, no worker free), the results are keyword
    matches only, with `vector: false`, instead of an error.
    """
    vector, error = question_vector(embedder, q)
    hits = hybrid_search(session, q, vector, site=site, chunker=chunker, limit=limit)
    return HybridResults(query=q, vector=vector is not None, vector_error=error, hits=hits)


def question_vector(
    embedder: QueuedQueryEmbedder | None, question: str
) -> tuple[list[float] | None, str | None]:
    """The question's vector, or None and the reason it has none."""
    if embedder is None:
        return None, "QWEN_API_KEY is not set: keyword search only"
    vector, error = embedder.vector(question)
    if error is not None:
        logger.warning("hybrid search without vectors: %s", error)
    return vector, error
