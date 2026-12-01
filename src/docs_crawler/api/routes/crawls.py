"""Crawls: the list, and one crawl's progress and problems."""

from datetime import datetime
from typing import Annotated, Final

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from docs_crawler.api.deps import SessionDep, UserDep
from docs_crawler.db.models import Crawl, CrawlMode, DeadLetter, Document, Fetch, RejectedDocument
from docs_crawler.processing.clean import Site

router = APIRouter(tags=["crawls"])

LAST_REJECTIONS: Final = 5


class CrawlSummary(BaseModel):
    id: int
    site: Site
    mode: CrawlMode
    status: str
    max_pages: int
    pages_queued: int
    pages_fetched: int
    pages_failed: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class Rejection(BaseModel):
    url: str
    reason: str
    rejected_at: datetime


class CrawlDetail(CrawlSummary):
    seeds: list[str]
    documents_stored: int  # new documents and new versions this crawl saved
    rejected: int
    last_rejections: list[Rejection]
    dead_letters: int


@router.get("/crawls", summary="Crawls, newest first")
def list_crawls(
    session: SessionDep, user: UserDep, limit: Annotated[int, Query(ge=1, le=100)] = 20
) -> list[CrawlSummary]:
    crawls = session.execute(select(Crawl).order_by(Crawl.id.desc()).limit(limit)).scalars()
    return [_summary(crawl) for crawl in crawls]


@router.get("/crawls/{crawl_id}", summary="One crawl's progress and problems")
def get_crawl(crawl_id: int, session: SessionDep, user: UserDep) -> CrawlDetail:
    crawl = session.get(Crawl, crawl_id)
    if crawl is None:
        raise HTTPException(404, f"There is no crawl {crawl_id}.")
    rejections = session.execute(
        select(RejectedDocument)
        .where(RejectedDocument.crawl_id == crawl_id)
        .order_by(RejectedDocument.id.desc())
        .limit(LAST_REJECTIONS)
    ).scalars()
    return CrawlDetail(
        **_summary(crawl).model_dump(),
        seeds=crawl.seeds,
        documents_stored=_documents_stored(session, crawl_id),
        rejected=session.execute(
            select(func.count())
            .select_from(RejectedDocument)
            .where(RejectedDocument.crawl_id == crawl_id)
        ).scalar_one(),
        last_rejections=[
            Rejection(url=row.url, reason=row.reason, rejected_at=row.rejected_at)
            for row in rejections
        ],
        dead_letters=session.execute(
            select(func.count()).select_from(DeadLetter).where(DeadLetter.crawl_id == crawl_id)
        ).scalar_one(),
    )


def _documents_stored(session: Session, crawl_id: int) -> int:
    """A document a fetch created has that fetch's time as its crawl time."""
    query = (
        select(func.count())
        .select_from(Fetch)
        .join(
            Document,
            and_(Document.page_id == Fetch.page_id, Document.crawled_at == Fetch.fetched_at),
        )
        .where(Fetch.crawl_id == crawl_id)
    )
    return session.execute(query).scalar_one()


def _summary(crawl: Crawl) -> CrawlSummary:
    return CrawlSummary.model_validate(crawl, from_attributes=True)
