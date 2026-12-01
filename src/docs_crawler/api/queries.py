"""Query pieces several routes share."""

from sqlalchemy import Subquery, func, select

from docs_crawler.db.models import Document


def latest_versions() -> Subquery:
    """(page_id, version) of each page's newest stored version."""
    return (
        select(Document.page_id, func.max(Document.version).label("version"))
        .group_by(Document.page_id)
        .subquery("latest")
    )
