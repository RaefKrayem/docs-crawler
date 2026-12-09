"""What only an admin may do: start crawls, and look at and retry dead letters.

Dead letters hold crawl jobs (a crawl and URL) and Phase 2 model jobs (a job key).
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from docs_crawler.api.deps import AdminDep, ModelJobDep, PipelineDep, SessionDep
from docs_crawler.api.routes.crawls import CrawlSummary
from docs_crawler.crawler.pipeline import (
    BrowserNotConfiguredError,
    DeadLetterAlreadyRetriedError,
    DeadLetterNotFoundError,
    SeedBlockedError,
    retry_dead_letter,
    start_crawl,
)
from docs_crawler.db.models import Crawl, CrawlMode, DeadLetter, DeadLetterKind
from docs_crawler.db.repository import CrawlAlreadyStartedError
from docs_crawler.llm.jobs import retry_model_dead_letter
from docs_crawler.processing.clean import Site

router = APIRouter()
ADMIN_ONLY = "Admin only."
MAX_IDEMPOTENCY_KEY_LENGTH = 255


class NewCrawl(BaseModel):
    site: Site = Field(examples=["python_docs"])
    mode: CrawlMode = "full"
    max_pages: int | None = Field(
        default=None, ge=1, description="Stop after this many pages (default: the site's cap)"
    )


class DeadLetterOut(BaseModel):
    id: int
    kind: DeadLetterKind
    crawl_id: int | None  # crawl jobs only
    url: str | None  # always for crawl jobs; the page a model job is about, if any
    job_key: str | None  # model jobs only, e.g. "document:<id>"
    last_error: str
    attempts: int
    created_at: datetime
    retried_at: datetime | None


class Retried(BaseModel):
    dead_letter_id: int
    kind: DeadLetterKind
    crawl_id: int | None
    url: str | None


@router.post(
    "/crawls",
    status_code=201,
    tags=["crawls"],
    summary="Start a crawl of one site",
    description=f"{ADMIN_ONLY} The site's seeds are queued for the workers. 409 if the site "
    "cannot be crawled now (a seed blocked by robots.txt, or no browser for a site that "
    "needs one); 422 for a page cap above the site's own.\n\n"
    "Send an `Idempotency-Key` (for example a random UUID) to make the request safe to "
    "send again: a repeat with the same key starts nothing and returns the crawl the first "
    "request started, with the header `Idempotent-Replayed: true`. A key belongs to one "
    "request: reusing it for a different site, mode or page cap is a 422.",
)
def create_crawl(
    new: NewCrawl,
    session: SessionDep,
    deps: PipelineDep,
    admin: AdminDep,
    response: Response,
    idempotency_key: Annotated[
        str | None,
        Header(
            min_length=1,
            max_length=MAX_IDEMPOTENCY_KEY_LENGTH,
            description="Any unique string per intended crawl; resend it on a retry.",
        ),
    ] = None,
) -> CrawlSummary:
    config = deps.configs[new.site]
    if new.max_pages is not None and new.max_pages > config.max_pages:
        raise HTTPException(422, f"max_pages can be at most {config.max_pages} for {new.site}.")
    max_pages = new.max_pages or config.max_pages
    try:
        crawl_id = start_crawl(
            deps,
            config,
            max_pages,
            new.mode,
            requested_by=admin.id,
            idempotency_key=idempotency_key,
        )
    except (SeedBlockedError, BrowserNotConfiguredError) as error:
        raise HTTPException(409, str(error)) from error
    except CrawlAlreadyStartedError as already:
        first = session.get_one(Crawl, already.crawl_id)
        if (first.site, first.mode, first.max_pages) != (new.site, new.mode, max_pages):
            raise HTTPException(
                422, "This Idempotency-Key was already used for a different crawl; send a new key."
            ) from already
        response.headers["Idempotent-Replayed"] = "true"
        return CrawlSummary.model_validate(first, from_attributes=True)
    return CrawlSummary.model_validate(session.get_one(Crawl, crawl_id), from_attributes=True)


@router.get(
    "/dlq",
    tags=["dead letters"],
    summary="Jobs that kept failing",
    description=f"{ADMIN_ONLY} Newest first; filter by crawl, or by whether they were sent back.",
)
def list_dead_letters(
    session: SessionDep,
    admin: AdminDep,
    crawl_id: int | None = None,
    retried: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[DeadLetterOut]:
    query = select(DeadLetter).order_by(DeadLetter.id.desc()).limit(limit)
    if crawl_id is not None:
        query = query.where(DeadLetter.crawl_id == crawl_id)
    if retried is not None:
        sent_back = DeadLetter.retried_at.is_not(None)
        query = query.where(sent_back if retried else ~sent_back)
    return [
        DeadLetterOut.model_validate(letter, from_attributes=True)
        for letter in session.execute(query).scalars()
    ]


@router.post(
    "/dlq/{dead_letter_id}/retry",
    status_code=202,
    tags=["dead letters"],
    summary="Send a dead letter's job back for a fresh set of attempts",
    description=f"{ADMIN_ONLY} A crawl job goes back to the crawl workers, and its crawl "
    "runs again until the job ends; a model job goes back to its own queue. 409 if it was "
    "already sent back and has not ended yet.",
)
def retry(
    dead_letter_id: int,
    session: SessionDep,
    deps: PipelineDep,
    model_deps: ModelJobDep,
    admin: AdminDep,
) -> Retried:
    letter = session.get(DeadLetter, dead_letter_id)
    if letter is None:
        raise HTTPException(404, f"there is no dead letter {dead_letter_id}")
    try:
        if letter.kind == "crawl":
            job = retry_dead_letter(deps, dead_letter_id)
            return Retried(
                dead_letter_id=dead_letter_id, kind="crawl", crawl_id=job.crawl_id, url=job.url
            )
        model_job = retry_model_dead_letter(model_deps, dead_letter_id)
    except DeadLetterNotFoundError as error:
        raise HTTPException(404, str(error)) from error
    except DeadLetterAlreadyRetriedError as error:
        raise HTTPException(409, str(error)) from error
    return Retried(
        dead_letter_id=dead_letter_id, kind=model_job.kind, crawl_id=None, url=model_job.url
    )
