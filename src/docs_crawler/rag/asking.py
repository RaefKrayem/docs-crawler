"""Answer one question with cited sentences: the `answer_question` job on the `ask` queue.

1. Hybrid search finds the 20 best current chunks.
2. The question is refused without a model call when even the closest chunk is too far
   (ANSWER_MAX_DISTANCE): the fused score only orders chunks, while the cosine distance
   says how close they are to the question.
3. Up to 8 chunks become the sources: first the best 2 of every site with a close chunk,
   so a question about Python and JavaScript gets both, then the rest by fused score.
4. The model answers from the numbered sources; its citations are checked
   (rag/citations.py) and the result is stored on the ask.

In graph mode (graph/retrieval.py) the sources are first the chunks behind the graph facts
the question leads to, then the closest search hits, up to 8 in all. The model is shown
the facts too, and the subgraph is stored with the answer.

Safe to run twice: the result replaces the ask's earlier one. A finished ask (done or
refused) is not answered again; a failed one is, when an admin sends its dead letter back.
"""

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from pydantic import TypeAdapter
from redis import Redis
from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from docs_crawler.db.models import Ask, AskMode, AskStatus, Chunker, ModelJobKind
from docs_crawler.graph.retrieval import (
    QUESTION_PROMPT,
    GraphQuestion,
    Subgraph,
    chunk_hits,
    fact_lines,
    find_start_nodes,
    graph_context,
)
from docs_crawler.llm.interface import ChatModel, Embedder
from docs_crawler.llm.jobs import ModelJob
from docs_crawler.processing.clean import Site
from docs_crawler.rag.answer import GRAPH_SYSTEM_PROMPT, SYSTEM_PROMPT, Answer, user_message
from docs_crawler.rag.citations import CheckedAnswer, check_answer
from docs_crawler.rag.search import HybridHit, hybrid_search, query_vector

ANSWER_TASK: Final = "docs_crawler.answer_question"
ASK_KIND: ModelJobKind = "ask"
SEARCHED: Final = 20  # chunks the sources are chosen from
SOURCES: Final = 8  # chunks sent to the model at most
PER_SITE: Final = 2  # chunks kept first from each site with a close chunk
TOO_FAR: Final = "no documentation chunk is close enough to the question"
FINISHED: Final = ("done", "refused")
logger = logging.getLogger(__name__)


class AskNotFoundError(LookupError):
    """The job names an ask that is not in the database."""


@dataclass(frozen=True)
class AskDeps:
    session_factory: sessionmaker[Session]
    chat: ChatModel
    embedder: Embedder
    redis: Redis  # the cache of question embeddings
    max_distance: float


@dataclass(frozen=True)
class AskResult:
    status: AskStatus
    sources: int  # chunks sent to the model; 0 when it was not asked
    removed: int  # citations and sentences the checks removed


@dataclass(frozen=True)
class _Question:
    """What the job needs of the ask, read once, so no row outlives its session."""

    text: str
    mode: AskMode
    site: Site | None
    chunker: Chunker
    status: AskStatus


@dataclass(frozen=True)
class _Prompt:
    """What the model is sent, and what the ask stores besides the answer."""

    sources: list[HybridHit]
    system: str
    user: str
    retrieved: list[HybridHit]  # every chunk looked at, the sources included
    subgraph: Subgraph | None


def ask_job(ask_id: uuid.UUID | str, attempt: int = 0) -> ModelJob:
    """The queue message that answers one ask."""
    return ModelJob(
        task=ANSWER_TASK,
        kind=ASK_KIND,
        key=f"ask:{ask_id}",
        url=None,
        args={"ask_id": str(ask_id)},
        attempt=attempt,
    )


def answer_question(ask_id: uuid.UUID, deps: AskDeps) -> AskResult:
    """Search, choose the sources, ask the model, check and store (see the docstring)."""
    with deps.session_factory() as session:
        question = _load(session, ask_id)
    if question.status in FINISHED:
        logger.info("ask %s: already %s", ask_id, question.status)
        return AskResult(status=question.status, sources=0, removed=0)

    vector = query_vector(deps.redis, deps.embedder, question.text)
    with deps.session_factory() as session:
        hits = hybrid_search(
            session,
            question.text,
            vector,
            site=question.site,
            chunker=question.chunker,
            limit=SEARCHED,
        )
    if question.mode == "graph":
        prompt = _graph_prompt(question, vector, hits, deps)
    else:
        sources = choose_sources(hits, deps.max_distance)
        prompt = _Prompt(
            sources, SYSTEM_PROMPT, user_message(question.text, sources), list(hits), None
        )
    checked = None
    if prompt.sources:
        answer = deps.chat.structured("answer", prompt.system, prompt.user, Answer)
        checked = check_answer(answer, prompt.sources)
    with deps.session_factory.begin() as session:
        result = _save(session, ask_id, prompt, checked)
    logger.info(
        "ask %s: %s, %s sources, %s removed", ask_id, result.status, result.sources, result.removed
    )
    return result


def choose_sources(
    hits: Sequence[HybridHit], max_distance: float, size: int = SOURCES, per_site: int = PER_SITE
) -> list[HybridHit]:
    """The chunks to answer from, in fused order; none when no hit is close enough."""
    close_sites = [
        hit.site for hit in hits if hit.distance is not None and hit.distance <= max_distance
    ]
    if not close_sites:
        return []
    first: list[HybridHit] = []
    for site in dict.fromkeys(close_sites):
        first += [hit for hit in hits if hit.site == site][:per_site]
    rest = [hit for hit in hits if hit not in first]
    chosen = {hit.chunk_id for hit in (first + rest)[:size]}
    return [hit for hit in hits if hit.chunk_id in chosen]


def _graph_prompt(
    question: _Question, vector: list[float], hits: Sequence[HybridHit], deps: AskDeps
) -> _Prompt:
    """Sources from the graph facts first, then the closest search hits."""
    found = deps.chat.structured("answer", QUESTION_PROMPT, question.text, GraphQuestion)
    with deps.session_factory() as session:
        starts = find_start_nodes(session, found.entities)
        context = graph_context(session, starts, found.relations, vector, site=question.site)
        evidence = chunk_hits(session, context.chunk_ids, vector)
    others = [hit for hit in hits if hit.chunk_id not in context.chunk_ids]
    sources = evidence + choose_sources(others, deps.max_distance, size=SOURCES - len(evidence))
    numbers = {source.chunk_id: number for number, source in enumerate(sources, start=1)}
    facts = fact_lines(context, numbers)
    logger.info(
        "graph ask: entities %s, %s start nodes, %s facts", found.entities, len(starts), len(facts)
    )
    return _Prompt(
        sources,
        GRAPH_SYSTEM_PROMPT,
        user_message(question.text, sources, facts),
        evidence + others,
        context.subgraph,
    )


def mark_failed(session_factory: sessionmaker[Session], ask_id: uuid.UUID, reason: str) -> None:
    """Record why the job gave up, so the person who asked sees it."""
    with session_factory.begin() as session:
        session.execute(
            update(Ask)
            .where(Ask.id == ask_id)
            .values(status="failed", error=reason, answered_at=datetime.now(UTC))
        )


def _load(session: Session, ask_id: uuid.UUID) -> _Question:
    ask = session.get(Ask, ask_id)
    if ask is None:
        raise AskNotFoundError(f"there is no ask {ask_id}")
    return _Question(
        text=ask.question,
        mode=TypeAdapter(AskMode).validate_python(ask.mode),
        site=None if ask.site is None else TypeAdapter(Site).validate_python(ask.site),
        chunker=TypeAdapter(Chunker).validate_python(ask.chunker),
        status=TypeAdapter(AskStatus).validate_python(ask.status),
    )


def _save(
    session: Session, ask_id: uuid.UUID, prompt: _Prompt, checked: CheckedAnswer | None
) -> AskResult:
    refusal = TOO_FAR if checked is None else checked.refusal
    status: AskStatus = "refused" if refusal is not None else "done"
    numbers = {source.chunk_id: number for number, source in enumerate(prompt.sources, 1)}
    session.execute(
        update(Ask)
        .where(Ask.id == ask_id)
        .values(
            status=status,
            answer=None if checked is None else checked.model_dump(mode="json"),
            refusal_reason=refusal,
            error=None,
            retrieved=[
                {
                    **hit.model_dump(mode="json", exclude={"text"}),
                    "source": numbers.get(hit.chunk_id),
                }
                for hit in prompt.retrieved
            ],
            subgraph=None if prompt.subgraph is None else prompt.subgraph.model_dump(mode="json"),
            answered_at=datetime.now(UTC),
        )
    )
    return AskResult(
        status=status,
        sources=len(prompt.sources),
        removed=0 if checked is None else len(checked.removed),
    )
