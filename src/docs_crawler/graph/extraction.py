"""Extract the facts of one chunk with the LLM and store them in the graph.

Safe to run twice, and cheap the second time:

- an answer is cached by (chunk text, model, prompt version), in its own transaction,
  right after the call, so a job that dies after paying never pays again. The cache
  holds the answer as the model gave it; the checks run on every use, so a fixed check
  applies to cached answers without a new call;
- the chunk's old evidence and rejections are deleted and written anew in one
  transaction, so a second run leaves the same rows.

Only current `section` chunks are extracted: `window` chunks repeat the same text, an
old version's facts would be outdated, and the Python index pages are lists of links.
"""

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from pydantic import TypeAdapter
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from docs_crawler.db.models import (
    Chunk,
    Document,
    ExtractionCache,
    ModelJobKind,
    RejectedExtraction,
)
from docs_crawler.graph.answer import PROMPT_VERSION, Extraction
from docs_crawler.graph.checks import CheckedFacts, check_answer
from docs_crawler.graph.keys import page_language
from docs_crawler.graph.prompt import SYSTEM_PROMPT, user_message
from docs_crawler.graph.site_facts import site_fact_mentions, store_site_facts
from docs_crawler.graph.store import delete_chunk_evidence, store_facts
from docs_crawler.llm.interface import ChatModel
from docs_crawler.llm.jobs import ModelJob
from docs_crawler.processing.clean import Site

EXTRACT_TASK: Final = "docs_crawler.extract_chunk"
EXTRACT_KIND: ModelJobKind = "extract"
EXTRACTED_CHUNKER: Final = "section"
# genindex-A.html, genindex-all.html, py-modindex.html: lists of links, no facts.
INDEX_PAGE: Final = re.compile(r"/(genindex(-[^/]*)?|py-modindex)\.html$")
logger = logging.getLogger(__name__)


class ChunkNotFoundError(LookupError):
    """The job names a chunk that is not in the database."""


@dataclass(frozen=True)
class ExtractDeps:
    session_factory: sessionmaker[Session]
    chat: ChatModel


@dataclass(frozen=True)
class ExtractResult:
    nodes: int
    edges: int
    rejected: int
    cached: bool  # the answer came from the cache: no model call
    skipped: bool = False  # not a chunk to extract (see the module docstring)


@dataclass(frozen=True)
class _Source:
    """What the job needs of the chunk, read once, so no row outlives its session."""

    site: Site
    url: str
    text: str
    text_hash: str
    skip_reason: str | None
    site_fields: dict[str, str]


def extract_job(chunk_id: int, url: str, attempt: int = 0) -> ModelJob:
    """The queue message that extracts one chunk."""
    return ModelJob(
        task=EXTRACT_TASK,
        kind=EXTRACT_KIND,
        key=f"chunk:{chunk_id}",
        url=url,
        args={"chunk_id": chunk_id, "url": url},
        attempt=attempt,
    )


def is_index_page(url: str) -> bool:
    return INDEX_PAGE.search(url) is not None


def extract_chunk(chunk_id: int, deps: ExtractDeps) -> ExtractResult:
    """Ask for, check and store the facts of one chunk (see the module docstring)."""
    with deps.session_factory.begin() as session:
        source = _load(session, chunk_id)
        if source.skip_reason is not None:
            _mark_extracted(session, chunk_id)
            logger.info("chunk %s: not extracted (%s)", chunk_id, source.skip_reason)
            return ExtractResult(nodes=0, edges=0, rejected=0, cached=True, skipped=True)
        answer = _cached_answer(session, source.text_hash, deps.chat.model)

    known = site_fact_mentions(source.site, source.site_fields)
    cached = answer is not None
    if answer is None:
        answer = deps.chat.structured(
            "extract", SYSTEM_PROMPT, user_message(source.text, known), Extraction
        )
        with deps.session_factory.begin() as session:
            _cache_answer(session, source.text_hash, deps.chat.model, answer)

    language = page_language(source.site, source.site_fields)
    checked = check_answer(answer, source.text, language, known)
    with deps.session_factory.begin() as session:
        _replace_facts(session, chunk_id, source.site_fields, checked)
    for rejection in checked.rejections:
        logger.warning("chunk %s: rejected %s: %s", chunk_id, rejection.reason, rejection.item)
    logger.info(
        "chunk %s: %s nodes, %s edges, %s rejected%s",
        chunk_id,
        len(checked.nodes),
        len(checked.edges),
        len(checked.rejections),
        " (cached answer)" if cached else "",
    )
    return ExtractResult(
        nodes=len(checked.nodes),
        edges=len(checked.edges),
        rejected=len(checked.rejections),
        cached=cached,
    )


def _load(session: Session, chunk_id: int) -> _Source:
    row = session.execute(
        select(Chunk, Document.site_fields)
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.id == chunk_id)
    ).one_or_none()
    if row is None:
        raise ChunkNotFoundError(f"there is no chunk {chunk_id}")
    chunk, site_fields = row
    return _Source(
        site=_site(chunk.site),
        url=chunk.url,
        text=chunk.text,
        text_hash=chunk.text_hash,
        skip_reason=_why_skipped(chunk),
        site_fields=dict(site_fields or {}),
    )


def _why_skipped(chunk: Chunk) -> str | None:
    if chunk.chunker != EXTRACTED_CHUNKER:
        return f"a {chunk.chunker} chunk"
    if not chunk.is_current:
        return "an old version"
    if is_index_page(chunk.url):
        return "an index page"
    return None


def _site(value: str) -> Site:
    return TypeAdapter(Site).validate_python(value)


def _cached_answer(session: Session, text_hash: str, model: str) -> Extraction | None:
    answer = session.scalar(
        select(ExtractionCache.answer).where(
            ExtractionCache.text_hash == text_hash,
            ExtractionCache.model == model,
            ExtractionCache.prompt_version == PROMPT_VERSION,
        )
    )
    return None if answer is None else Extraction.model_validate(answer)


def _cache_answer(session: Session, text_hash: str, model: str, answer: Extraction) -> None:
    session.execute(
        insert(ExtractionCache)
        .values(
            text_hash=text_hash,
            model=model,
            prompt_version=PROMPT_VERSION,
            answer=answer.model_dump(mode="json"),
        )
        .on_conflict_do_nothing()
    )


def _replace_facts(
    session: Session, chunk_id: int, site_fields: Mapping[str, str], checked: CheckedFacts
) -> None:
    """What the chunk says now replaces what it said before, all in one transaction."""
    chunk = session.get_one(Chunk, chunk_id, with_for_update=True)
    if not chunk.is_current:
        # A newer version was indexed while the model answered: its facts are outdated.
        logger.info("chunk %s: replaced while extracting, facts not stored", chunk_id)
        _mark_extracted(session, chunk.id)
        return
    delete_chunk_evidence(session, chunk.id)
    session.execute(delete(RejectedExtraction).where(RejectedExtraction.chunk_id == chunk.id))
    if chunk.position == 0:  # the page's site-field facts are evidence of its first chunk
        store_site_facts(session, chunk, site_fields)
    store_facts(session, chunk, checked.nodes, checked.edges)
    if checked.rejections:
        session.execute(
            insert(RejectedExtraction).values(
                [
                    {"chunk_id": chunk.id, "reason": r.reason, "item": r.item}
                    for r in checked.rejections
                ]
            )
        )
    _mark_extracted(session, chunk.id)


def _mark_extracted(session: Session, chunk_id: int) -> None:
    session.execute(
        update(Chunk).where(Chunk.id == chunk_id).values(extracted_at=datetime.now(UTC))
    )
