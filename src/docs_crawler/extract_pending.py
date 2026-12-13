"""Queue an extract job for every current section chunk not extracted yet.

    python -m docs_crawler.extract_pending [--site SITE ...] [--limit N]

Inside Docker: `docker compose exec api python -m docs_crawler.extract_pending`. The
model-worker containers take the jobs from the `extract` queue. Running it twice is safe:
a chunk extracted twice keeps the same facts, and its cached answer costs nothing.

Sites go in a fixed order, the Python docs first, then DevDocs, then MDN, so a run that
is stopped early still leaves whole sites done. The Python index pages (genindex,
py-modindex) are lists of links and are not queued.
"""

import argparse
import logging
from collections.abc import Sequence

from sqlalchemy import case, not_, select
from sqlalchemy.orm import Session

from docs_crawler.config import get_settings
from docs_crawler.db.models import SITES, Chunk
from docs_crawler.db.session import create_db_engine, create_session_factory
from docs_crawler.graph.extraction import EXTRACTED_CHUNKER, INDEX_PAGE, extract_job
from docs_crawler.index_pending import DOCUMENTATION_SITES
from docs_crawler.worker.app import use_broker_from_settings
from docs_crawler.worker.model_tasks import send_model_job


def pending_chunks(
    session: Session, sites: Sequence[str], limit: int | None
) -> list[tuple[int, str]]:
    """Current section chunks of `sites` not extracted yet, in queue order, with URLs."""
    site_order = case(
        {site: rank for rank, site in enumerate(DOCUMENTATION_SITES)},
        value=Chunk.site,
        else_=len(DOCUMENTATION_SITES),
    )
    query = (
        select(Chunk.id, Chunk.url)
        .where(
            Chunk.chunker == EXTRACTED_CHUNKER,
            Chunk.is_current,
            Chunk.extracted_at.is_(None),
            Chunk.site.in_(sites),
            not_(Chunk.url.regexp_match(INDEX_PAGE.pattern)),
        )
        .order_by(site_order, Chunk.id)
        .limit(limit)
    )
    return [(chunk_id, url) for chunk_id, url in session.execute(query)]


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m docs_crawler.extract_pending",
        description="Queue an extract job for every current section chunk not extracted yet.",
    )
    parser.add_argument(
        "--site",
        action="append",
        choices=SITES,
        help="extract this site (repeat for more); default: the three documentation sites",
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
        pending = pending_chunks(session, args.site or DOCUMENTATION_SITES, args.limit)
    for chunk_id, url in pending:
        send_model_job(extract_job(chunk_id, url))
    print(f"Queued {len(pending)} extract jobs on the 'extract' queue.")


if __name__ == "__main__":
    main()
