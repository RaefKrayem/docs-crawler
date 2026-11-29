"""Idempotent writes: running the same job twice leaves the database as after one run.

Every insert uses `ON CONFLICT DO NOTHING` against the unique rules in `models.py`, so a
retried or re-delivered job inserts nothing new instead of failing or duplicating rows.
These functions never commit: the caller owns the transaction (one per page).
"""

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from docs_crawler.db.models import Document, Page
from docs_crawler.processing.blocks import (
    Block,
    CodeBlock,
    HeadingBlock,
    ListBlock,
    ParagraphBlock,
    TableBlock,
)
from docs_crawler.processing.clean import Site
from docs_crawler.processing.schema import CleanDocument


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
