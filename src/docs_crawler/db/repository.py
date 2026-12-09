"""Idempotent writes: running the same job twice leaves the database as after one run.

Every insert uses `ON CONFLICT DO NOTHING` against the unique rules in `models.py`, so a
retried or re-delivered job inserts nothing new instead of failing or duplicating rows.
These functions never commit: the caller owns the transaction (one per page).
"""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import Insert, insert
from sqlalchemy.orm import Session

from docs_crawler.crawler.fetch import FetchResult
from docs_crawler.crawler.links import Link as FoundLink
from docs_crawler.db.models import (
    Crawl,
    CrawlMode,
    DeadLetter,
    Document,
    DocumentEvent,
    EventType,
    Fetch,
    Link,
    ModelJobKind,
    Page,
    RejectedDocument,
)
from docs_crawler.processing.blocks import (
    Block,
    CodeBlock,
    HeadingBlock,
    ListBlock,
    ParagraphBlock,
    TableBlock,
)
from docs_crawler.processing.change import NOT_MODIFIED
from docs_crawler.processing.clean import Site
from docs_crawler.processing.schema import CleanDocument


class CrawlAlreadyStartedError(Exception):
    """The admin already started a crawl with this Idempotency-Key; nothing new was made."""

    def __init__(self, crawl_id: int) -> None:
        super().__init__(f"crawl {crawl_id} was already started with this Idempotency-Key")
        self.crawl_id = crawl_id


def create_crawl(
    session: Session,
    *,
    site: Site,
    mode: CrawlMode,
    max_pages: int,
    seeds: Sequence[str],
    requested_by: int | None = None,
    idempotency_key: str | None = None,
) -> int:
    """Create a crawl that is running from now on, and return its id.

    Raises CrawlAlreadyStartedError if `requested_by` already started a crawl with
    `idempotency_key`. The unique constraint decides, so of two requests sent at once
    with the same key only one creates a crawl: Postgres makes the second wait for the
    first one's transaction, then reports the conflict.
    """
    inserted = session.execute(
        insert(Crawl)
        .values(
            site=site,
            mode=mode,
            max_pages=max_pages,
            seeds=list(seeds),
            status="running",
            started_at=datetime.now(UTC),
            requested_by=requested_by,
            idempotency_key=idempotency_key,
        )
        .on_conflict_do_nothing(index_elements=[Crawl.requested_by, Crawl.idempotency_key])
        .returning(Crawl.id)
    ).scalar_one_or_none()
    if inserted is not None:
        return inserted
    existing = session.execute(
        select(Crawl.id).where(
            Crawl.requested_by == requested_by, Crawl.idempotency_key == idempotency_key
        )
    ).scalar_one()
    raise CrawlAlreadyStartedError(existing)


def upsert_page(session: Session, *, site: Site, url: str) -> int:
    """Return the id of the page with this canonical `url`, creating the page if needed."""
    inserted = session.execute(
        insert(Page)
        .values(site=site, url=url)
        .on_conflict_do_nothing(index_elements=[Page.url])
        .returning(Page.id)
    ).scalar_one_or_none()
    if inserted is not None:
        return inserted
    # Already there, possibly just inserted by another worker: Postgres waits for that
    # worker's transaction before reporting the conflict, so the row is visible now.
    return session.execute(select(Page.id).where(Page.url == url)).scalar_one()


def save_document(session: Session, page_id: int, document: CleanDocument) -> bool:
    """Store one document version; return False if it was already stored.

    "Already stored" means the same id (a re-run job), the same version number, or the
    same content hash for this page (unchanged content never becomes a new version).
    """
    inserted = session.execute(
        insert(Document)
        .values(
            id=document.id,
            page_id=page_id,
            version=document.version,
            title=document.title,
            blocks=[block.model_dump(mode="json") for block in document.blocks],
            body_text=body_text(document.blocks),
            content_hash=document.content_hash,
            crawled_at=document.crawled_at,
            site_fields=document.site_fields,
        )
        .on_conflict_do_nothing()
        .returning(Document.id)
    ).scalar_one_or_none()
    return inserted is not None


@dataclass(frozen=True)
class LatestVersion:
    """The newest stored version of a page: what a re-crawl is compared with."""

    id: uuid.UUID
    version: int
    content_hash: str


def latest_document(session: Session, page_id: int) -> LatestVersion | None:
    """Return the page's newest version, or None if it was never stored."""
    row = session.execute(
        select(Document.id, Document.version, Document.content_hash)
        .where(Document.page_id == page_id)
        .order_by(Document.version.desc())
        .limit(1)
    ).one_or_none()
    return None if row is None else LatestVersion(row.id, row.version, row.content_hash)


def document_links(session: Session, document_id: uuid.UUID) -> list[FoundLink]:
    """Return a stored version's links, e.g. to follow them when the page answers 304."""
    rows = session.execute(
        select(Link.target_url, Link.text).where(Link.document_id == document_id).order_by(Link.id)
    )
    return [FoundLink(target_url=row.target_url, text=row.text) for row in rows]


def page_validators(session: Session, page_id: int) -> tuple[str | None, str | None]:
    """Return the ETag and Last-Modified from the page's last 2xx answer."""
    row = session.execute(select(Page.etag, Page.last_modified).where(Page.id == page_id)).one()
    return row.etag, row.last_modified


def update_page_after_fetch(session: Session, page_id: int, answer: FetchResult) -> None:
    """Record a fetch on the page itself.

    A 2xx answer brings new validators for the next conditional request. A 2xx or a 304
    means the page exists, so a page that was marked removed and came back is not anymore.
    """
    values: dict[str, object] = {"last_crawled_at": answer.fetched_at}
    if 200 <= answer.status < 300:
        values |= {"etag": answer.etag, "last_modified": answer.last_modified}
    if 200 <= answer.status < 300 or answer.status == NOT_MODIFIED:
        values["removed_at"] = None
    session.execute(update(Page).where(Page.id == page_id).values(values))


def mark_page_removed(session: Session, page_id: int, at: datetime) -> None:
    """Mark a page removed (never deleted); a page already marked keeps its first date."""
    session.execute(
        update(Page).where(Page.id == page_id, Page.removed_at.is_(None)).values(removed_at=at)
    )


def get_crawl(session: Session, crawl_id: int) -> Crawl:
    return session.get_one(Crawl, crawl_id)


def mark_unseen_pages_removed(session: Session, crawl: Crawl, prefixes: Sequence[str]) -> int:
    """Mark removed the site's pages under `prefixes` that this crawl did not see.

    Only for a crawl that saw the whole site (see `Crawl.seeds`). A page counts as seen if
    the crawl fetched it or gave up on it (a dead letter): a page that failed to answer is
    not gone. Returns how many pages were marked.
    """
    under_prefixes = or_(*(Page.url.startswith(prefix, autoescape=True) for prefix in prefixes))
    fetched = select(Fetch.page_id).where(Fetch.crawl_id == crawl.id)
    given_up = select(DeadLetter.url).where(DeadLetter.crawl_id == crawl.id)
    result = session.execute(
        update(Page)
        .where(
            Page.site == crawl.site,
            Page.removed_at.is_(None),
            under_prefixes,
            Page.id.not_in(fetched),
            Page.url.not_in(given_up),
        )
        .values(removed_at=func.now())
        .returning(Page.id)
    )
    return len(result.all())


def save_fetch(session: Session, *, crawl_id: int, page_id: int, result: FetchResult) -> bool:
    """Store one HTTP answer; return False if this crawl already has one for the page.

    False means the job already ran (a re-delivered message or a worker that crashed after
    committing), so the caller must not count or save anything a second time.
    """
    inserted = session.execute(
        insert(Fetch)
        .values(
            crawl_id=crawl_id,
            page_id=page_id,
            status_code=result.status,
            fetched_at=result.fetched_at,
            final_url=result.final_url,
            etag=result.etag,
            last_modified=result.last_modified,
            raw_html=result.html,
        )
        .on_conflict_do_nothing(index_elements=[Fetch.crawl_id, Fetch.page_id])
        .returning(Fetch.id)
    ).scalar_one_or_none()
    return inserted is not None


def get_fetch(session: Session, *, crawl_id: int, page_id: int) -> Fetch | None:
    """Return this crawl's answer for the page, or None if it was not fetched yet."""
    query = select(Fetch).where(Fetch.crawl_id == crawl_id, Fetch.page_id == page_id)
    return session.execute(query).scalar_one_or_none()


def save_links(session: Session, document_id: uuid.UUID, links: Sequence[FoundLink]) -> None:
    """Store a document's links; links it already has are skipped."""
    if not links:
        return  # INSERT with no rows is an SQL error
    session.execute(
        insert(Link)
        .values(
            [
                {"document_id": document_id, "target_url": link.target_url, "text": link.text}
                for link in links
            ]
        )
        .on_conflict_do_nothing()
    )


def save_rejection(session: Session, *, crawl_id: int, url: str, reason: str) -> None:
    """Store a page whose cleaned content failed validation, with the readable reason."""
    session.add(RejectedDocument(crawl_id=crawl_id, url=url, reason=reason))


def add_document_event(session: Session, document_id: uuid.UUID, event_type: EventType) -> None:
    """Announce a new document version to Phase 2 workers (the outbox); once per version."""
    session.execute(
        insert(DocumentEvent)
        .values(document_id=document_id, event_type=event_type)
        .on_conflict_do_nothing(index_elements=[DocumentEvent.document_id])
    )


def save_dead_letter(
    session: Session,
    *,
    crawl_id: int,
    url: str,
    error: str,
    attempts: int,
    payload: Mapping[str, object],
) -> bool:
    """Store a job that gave up; return True if this is a new failure to count.

    A new failure is a first dead letter for this crawl and URL, or one an admin sent back
    (`retried_at` set) failing again: then the row is updated, its attempts added up and
    `retried_at` cleared. Any other conflict is a copy of a job that already gave up, so
    nothing changes and False keeps it from being counted twice.
    """
    statement = insert(DeadLetter).values(
        crawl_id=crawl_id, url=url, last_error=error, attempts=attempts, payload=dict(payload)
    )
    return _store_dead_letter(session, statement, ["crawl_id", "url"])


def save_model_dead_letter(
    session: Session,
    *,
    kind: ModelJobKind,
    job_key: str,
    url: str | None,
    error: str,
    attempts: int,
    payload: Mapping[str, object],
) -> bool:
    """Store a model job that gave up; the same rules as `save_dead_letter`, per job key."""
    statement = insert(DeadLetter).values(
        kind=kind,
        job_key=job_key,
        url=url,
        last_error=error,
        attempts=attempts,
        payload=dict(payload),
    )
    return _store_dead_letter(session, statement, ["kind", "job_key"])


def _store_dead_letter(session: Session, statement: Insert, conflict: list[str]) -> bool:
    stored = session.execute(
        statement.on_conflict_do_update(
            index_elements=conflict,
            set_={
                "last_error": statement.excluded.last_error,
                "attempts": DeadLetter.attempts + statement.excluded.attempts,
                "retried_at": None,
            },
            where=DeadLetter.retried_at.is_not(None),
        ).returning(DeadLetter.id)
    ).scalar_one_or_none()
    return stored is not None


def get_dead_letter_for_update(session: Session, dead_letter_id: int) -> DeadLetter | None:
    """Return the dead letter, locked until the transaction ends (two admins, one retry)."""
    return session.get(DeadLetter, dead_letter_id, with_for_update=True)


def reopen_crawl(session: Session, crawl_id: int) -> None:
    """Take one failure off a crawl and keep it running until its retried job ends."""
    session.execute(
        update(Crawl)
        .where(Crawl.id == crawl_id)
        .values(
            status="running",
            finished_at=None,
            pages_failed=func.greatest(Crawl.pages_failed - 1, 0),
        )
    )


def count_fetch(session: Session, crawl_id: int, *, ok: bool) -> None:
    """Add one to the crawl's fetched or failed counter, atomically across workers."""
    column = Crawl.pages_fetched if ok else Crawl.pages_failed
    session.execute(update(Crawl).where(Crawl.id == crawl_id).values({column: column + 1}))


def record_queued(session: Session, crawl_id: int, pages_queued: int) -> None:
    """Raise the crawl's queued counter to `pages_queued` (the size of its seen set).

    GREATEST keeps the counter from going back when workers report out of order.
    """
    session.execute(
        update(Crawl)
        .where(Crawl.id == crawl_id)
        .values(pages_queued=func.greatest(Crawl.pages_queued, pages_queued))
    )


def finish_crawl(session: Session, crawl_id: int, pages_queued: int) -> bool:
    """Mark a running crawl finished; return False if it was not running (already done)."""
    finished = session.execute(
        update(Crawl)
        .where(Crawl.id == crawl_id, Crawl.status == "running")
        .values(
            status="finished",
            finished_at=func.now(),
            pages_queued=func.greatest(Crawl.pages_queued, pages_queued),
        )
        .returning(Crawl.id)
    ).scalar_one_or_none()
    return finished is not None


def fail_crawl(session: Session, crawl_id: int) -> None:
    """Mark a running crawl failed, e.g. when its first jobs could not be queued."""
    session.execute(
        update(Crawl)
        .where(Crawl.id == crawl_id, Crawl.status == "running")
        .values(status="failed", finished_at=func.now())
    )


def body_text(blocks: list[Block]) -> str:
    """Join the text of every block, one line each, for the full-text search column.

    The title is not included: the search column indexes it separately, with more weight.
    """
    return "\n".join(line for block in blocks for line in _block_lines(block))


def _block_lines(block: Block) -> list[str]:
    match block:
        case HeadingBlock() | ParagraphBlock() | CodeBlock():
            return [block.text]
        case ListBlock():
            return block.items
        case TableBlock():
            caption = [block.caption] if block.caption else []
            cells = [cell for row in [block.headers, *block.rows] for cell in row if cell]
            return caption + cells
