"""Documents (cleaned pages), their versions, who links to them, and the raw HTML."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, select

from docs_crawler.api.deps import SessionDep, UserDep
from docs_crawler.api.queries import latest_versions
from docs_crawler.db.models import Document, Fetch, Link, Page
from docs_crawler.processing.clean import Site

router = APIRouter(tags=["documents"])

Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


class DocumentSummary(BaseModel):
    id: uuid.UUID
    page_id: int
    url: str
    site: Site
    title: str
    version: int
    crawled_at: datetime


class DocumentList(BaseModel):
    total: int
    items: list[DocumentSummary]


class LinkOut(BaseModel):
    target_url: str
    text: str


class DocumentDetail(DocumentSummary):
    content_hash: str
    blocks: list[dict[str, object]] = Field(
        description="The cleaned content in page order; each block has a `type` "
        "(heading, paragraph, list, code, table) and its `heading_path`."
    )
    site_fields: dict[str, str]
    links: list[LinkOut]
    page_removed_at: datetime | None = Field(description="When the page was found gone")


class Version(BaseModel):
    id: uuid.UUID
    version: int
    content_hash: str
    crawled_at: datetime


class RawPage(BaseModel):
    page_id: int
    url: str
    final_url: str
    status_code: int
    fetched_at: datetime
    raw_html: str | None = Field(description="None for a 304 or an answer that was not HTML")


@router.get("/documents", summary="Each page's latest version, newest first")
def list_documents(
    session: SessionDep,
    user: UserDep,
    site: Site | None = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> DocumentList:
    latest = latest_versions()
    query = (
        select(Document, Page)
        .join(
            latest, and_(Document.page_id == latest.c.page_id, Document.version == latest.c.version)
        )
        .join(Page, Page.id == Document.page_id)
    )
    count = select(func.count()).select_from(latest).join(Page, Page.id == latest.c.page_id)
    if site is not None:
        query, count = query.where(Page.site == site), count.where(Page.site == site)
    rows = session.execute(
        query.order_by(Document.crawled_at.desc(), Document.id).limit(limit).offset(offset)
    ).all()
    return DocumentList(
        total=session.execute(count).scalar_one(),
        items=[_summary(document, page) for document, page in rows],
    )


@router.get("/documents/{document_id}", summary="One document version, with its content")
def get_document(document_id: uuid.UUID, session: SessionDep, user: UserDep) -> DocumentDetail:
    document, page = _document_and_page(session, document_id)
    links = session.execute(
        select(Link.target_url, Link.text).where(Link.document_id == document.id).order_by(Link.id)
    ).all()
    return DocumentDetail(
        **_summary(document, page).model_dump(),
        content_hash=document.content_hash,
        blocks=document.blocks,
        site_fields=document.site_fields,
        links=[LinkOut(target_url=target, text=text) for target, text in links],
        page_removed_at=page.removed_at,
    )


@router.get("/documents/{document_id}/versions", summary="Every stored version of the page")
def list_versions(document_id: uuid.UUID, session: SessionDep, user: UserDep) -> list[Version]:
    document, _ = _document_and_page(session, document_id)
    rows = session.execute(
        select(Document).where(Document.page_id == document.page_id).order_by(Document.version)
    ).scalars()
    return [
        Version(
            id=row.id, version=row.version, content_hash=row.content_hash, crawled_at=row.crawled_at
        )
        for row in rows
    ]


@router.get("/documents/{document_id}/linked-from", summary="Documents that link to this page")
def linked_from(
    document_id: uuid.UUID, session: SessionDep, user: UserDep, limit: Limit = 50
) -> list[DocumentSummary]:
    _, page = _document_and_page(session, document_id)
    latest = latest_versions()
    linking = (
        select(Document, Page)
        .join(
            latest, and_(Document.page_id == latest.c.page_id, Document.version == latest.c.version)
        )
        .join(Page, Page.id == Document.page_id)
        .where(Document.id.in_(select(Link.document_id).where(Link.target_url == page.url)))
        .order_by(Page.url)
        .limit(limit)
    )
    return [_summary(document, source) for document, source in session.execute(linking).all()]


@router.get("/pages/{page_id}/raw", summary="The page's latest answer, with its raw HTML")
def raw_page(page_id: int, session: SessionDep, user: UserDep) -> RawPage:
    row = session.execute(
        select(Fetch, Page)
        .join(Page, Page.id == Fetch.page_id)
        .where(Fetch.page_id == page_id)
        .order_by(Fetch.fetched_at.desc())
        .limit(1)
    ).one_or_none()
    if row is None:
        raise HTTPException(404, f"Page {page_id} was never fetched.")
    fetch, page = row
    return RawPage(
        page_id=page.id,
        url=page.url,
        final_url=fetch.final_url,
        status_code=fetch.status_code,
        fetched_at=fetch.fetched_at,
        raw_html=fetch.raw_html,
    )


def _document_and_page(session: SessionDep, document_id: uuid.UUID) -> tuple[Document, Page]:
    row = session.execute(
        select(Document, Page)
        .join(Page, Page.id == Document.page_id)
        .where(Document.id == document_id)
    ).one_or_none()
    if row is None:
        raise HTTPException(404, f"There is no document {document_id}.")
    return row.Document, row.Page


def _summary(document: Document, page: Page) -> DocumentSummary:
    return DocumentSummary.model_validate(
        {
            "id": document.id,
            "page_id": page.id,
            "url": page.url,
            "site": page.site,
            "title": document.title,
            "version": document.version,
            "crawled_at": document.crawled_at,
        }
    )
