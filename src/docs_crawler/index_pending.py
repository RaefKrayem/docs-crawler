"""Queue an index job for every document version not indexed yet (the back-fill).

    python -m docs_crawler.index_pending [--site SITE ...] [--limit N]

Inside Docker: `docker compose exec api python -m docs_crawler.index_pending`. The
model-worker containers take the jobs from the `index` queue. Running it twice is safe: a
job for a version already indexed adds nothing and embeds nothing.

By default only the three documentation sites are indexed; the local test site's pages
are made-up content for the Phase 1 demos, so they are indexed only when asked for
(`--site testsite`, for the re-indexing demo).
"""

import argparse
import logging
import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from docs_crawler.config import get_settings
from docs_crawler.db.models import SITES, Document, DocumentEvent, Page
from docs_crawler.db.session import create_db_engine, create_session_factory
from docs_crawler.processing.clean import Site
from docs_crawler.rag.indexing import index_job
from docs_crawler.worker.app import use_broker_from_settings
from docs_crawler.worker.model_tasks import send_model_job

DOCUMENTATION_SITES: tuple[Site, ...] = ("python_docs", "devdocs", "mdn")


def pending_documents(
    session: Session, sites: Sequence[str], limit: int | None
) -> list[tuple[uuid.UUID, str]]:
    """Document versions of `sites` not indexed yet, oldest first, with their URLs."""
    query = (
        select(DocumentEvent.document_id, Page.url)
        .join(Document, Document.id == DocumentEvent.document_id)
        .join(Page, Page.id == Document.page_id)
        .where(DocumentEvent.processed_at.is_(None), Page.site.in_(sites))
        .order_by(DocumentEvent.id)
        .limit(limit)
    )
    return [(document_id, url) for document_id, url in session.execute(query)]


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m docs_crawler.index_pending",
        description="Queue an index job for every document version not indexed yet.",
    )
    parser.add_argument(
        "--site",
        action="append",
        choices=SITES,
        help="index this site (repeat for more); default: the three documentation sites",
    )
    parser.add_argument("--limit", type=int, default=None, help="queue at most this many")
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1")
    return args


def main(argv: Sequence[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = parse_args(argv)
    settings = get_settings()
    use_broker_from_settings()
    with create_session_factory(create_db_engine(settings.database_url))() as session:
        pending = pending_documents(session, args.site or DOCUMENTATION_SITES, args.limit)
    for document_id, url in pending:
        send_model_job(index_job(document_id, url))
    print(f"Queued {len(pending)} index jobs on the 'index' queue.")


if __name__ == "__main__":
    main()
