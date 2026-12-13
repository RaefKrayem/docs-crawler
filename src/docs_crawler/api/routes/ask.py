"""Ask a question and read its cited answer.

The answer is written by the `answer_question` job on a model worker, never inside the
request: POST saves the question and queues the job (202), and GET returns the ask as it
is now, pending until the job has answered, refused or failed.
"""

import math
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path
from pydantic import BaseModel, Field

from docs_crawler.api.deps import ModelJobDep, RedisDep, SessionDep, SettingsDep, UserDep
from docs_crawler.crawler.ratelimit import RateLimiter
from docs_crawler.db.models import Ask, AskMode, AskStatus, Chunker
from docs_crawler.graph.retrieval import Subgraph
from docs_crawler.processing.clean import Site
from docs_crawler.rag.asking import ask_job
from docs_crawler.rag.citations import CheckedAnswer

router = APIRouter(tags=["ask"])


class NewAsk(BaseModel):
    question: str = Field(
        min_length=3, max_length=500, examples=["How do I read a JSON file into a dict?"]
    )
    site: Site | None = Field(default=None, description="Answer only from this site's pages")
    mode: AskMode = Field(
        default="rag",
        description="`rag`: hybrid search only. `graph`: also follow the knowledge graph from "
        "the entities the question names, and return the subgraph used.",
    )
    chunker: Chunker = "section"


class AskCreated(BaseModel):
    id: uuid.UUID
    status: AskStatus


class RetrievedChunk(BaseModel):
    """A chunk the search found for the question, and its number if it was sent as a source."""

    chunk_id: int
    document_id: uuid.UUID
    url: str
    site: Site
    chunker: Chunker
    heading_path: list[str]
    keyword_rank: int | None
    vector_rank: int | None
    score: float
    distance: float | None
    source: int | None = Field(description="Its number in the answer's citations, if sent")


class AskOut(BaseModel):
    id: uuid.UUID
    question: str
    mode: AskMode
    site: Site | None
    chunker: Chunker
    status: AskStatus
    answer: CheckedAnswer | None = Field(
        description="The kept sentences with their checked citations, and what was removed"
    )
    refusal_reason: str | None
    error: str | None
    retrieved: list[RetrievedChunk] | None
    subgraph: Subgraph | None = Field(
        description="Graph mode: the facts shown to the model, with the pages that state them"
    )
    created_at: datetime
    answered_at: datetime | None


@router.post(
    "/ask",
    status_code=202,
    summary="Ask a question; a model worker answers it with citations",
    description="Saves the question and queues its answer job. Poll `GET /api/ask/{id}` "
    "until the status is no longer `pending`. 429 after too many questions in a minute.",
)
def create_ask(
    new: NewAsk,
    session: SessionDep,
    user: UserDep,
    redis: RedisDep,
    settings: SettingsDep,
    jobs: ModelJobDep,
) -> AskCreated:
    per_minute = settings.asks_per_minute
    wait = RateLimiter(redis).acquire(f"ask:{user.id}", per_minute / 60, per_minute)
    if wait > 0:
        raise HTTPException(
            429, "Too many questions: wait and ask again.", {"Retry-After": str(math.ceil(wait))}
        )
    ask = Ask(
        user_id=user.id,
        question=new.question.strip(),
        mode=new.mode,
        site=new.site,
        chunker=new.chunker,
        status="pending",
    )
    session.add(ask)
    session.commit()  # before queueing: the job must find the row
    jobs.send(ask_job(ask.id), 0)
    return AskCreated(id=ask.id, status="pending")


@router.get("/ask/{ask_id}", summary="An ask and its answer, refusal or error")
def get_ask(ask_id: Annotated[uuid.UUID, Path()], session: SessionDep, user: UserDep) -> AskOut:
    """Only the user who asked, or an admin, sees an ask; anyone else gets 404, as if it
    did not exist."""
    ask = session.get(Ask, ask_id)
    if ask is None or (ask.user_id != user.id and user.role != "admin"):
        raise HTTPException(404, f"there is no ask {ask_id}")
    return AskOut.model_validate(ask, from_attributes=True)
