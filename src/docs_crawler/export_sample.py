"""The sample export: a slice of each crawled site, one JSON document per line.

    python -m docs_crawler.export_sample [--per-site 120] [--out export]

For each real site it writes the first `--per-site` pages (ordered by URL, so the sample is
the same from run to run) with every stored version, and every page of any site that has
more than one version; plus a README with the counts. Each line is a cleaned document as
the schema defines it (`CleanDocument`), with its links and whether the page was removed,
checked against that schema before it is written. Files over 10 MB are gzipped.
"""

import argparse
import gzip
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from docs_crawler.config import get_settings
from docs_crawler.db.models import Document, Link, Page
from docs_crawler.db.session import create_db_engine, create_session_factory
from docs_crawler.processing.clean import Site
from docs_crawler.processing.schema import CleanDocument

REAL_SITES: Final[tuple[Site, ...]] = ("mdn", "python_docs", "devdocs")
GZIP_ABOVE_BYTES: Final = 10 * 1024 * 1024


@dataclass
class SiteExport:
    site: Site
    path: Path
    documents: int = 0
    pages: int = 0
    multi_version: dict[str, int] = field(default_factory=dict)  # url -> versions


def export_line(
    document: CleanDocument, links: Sequence[tuple[str, str]], removed_at: datetime | None
) -> str:
    """One JSON line: the document's schema fields, its links, and the page's removed date."""
    record = document.model_dump(mode="json") | {
        "links": [{"target_url": target, "text": text} for target, text in links],
        "page_removed_at": None if removed_at is None else removed_at.isoformat(),
    }
    return json.dumps(record, ensure_ascii=False)


def export_site(session: Session, site: Site, out_dir: Path, per_site: int | None) -> SiteExport:
    """Write one site's file. `per_site=None` exports only its multi-version pages."""
    page_ids = _sample_pages(session, site, per_site) | _multi_version_pages(session, site)
    path = out_dir / f"{site}.jsonl"
    result = SiteExport(site=site, path=path, pages=len(page_ids))
    with path.open("w", encoding="utf-8", newline="\n") as out:
        for page, document in _documents(session, page_ids):
            clean = _validated(page, document)
            out.write(export_line(clean, _links(session, document), page.removed_at) + "\n")
            result.documents += 1
            if document.version > 1:
                result.multi_version[page.url] = max(
                    result.multi_version.get(page.url, 0), document.version
                )
    if path.stat().st_size > GZIP_ABOVE_BYTES:
        result.path = _gzip(path)
    return result


def write_readme(out_dir: Path, exports: Sequence[SiteExport], per_site: int) -> None:
    rows = "\n".join(
        f"| `{item.site}` | `{item.path.name}` | {item.pages} | {item.documents} | "
        f"{_size(item.path)} |"
        for item in exports
    )
    versions = (
        "\n".join(
            f"- `{url}`: versions 1 to {count}"
            for item in exports
            for url, count in sorted(item.multi_version.items())
        )
        or "- none"
    )
    (out_dir / "README.md").write_text(
        f"""# Sample export

A slice of each crawled site, made with `python -m docs_crawler.export_sample`.

| Site | File | Pages | Lines (document versions) | Size |
|---|---|---|---|---|
{rows}

Each real site holds its first {per_site} pages by URL with every stored version (for
DevDocs that is its JavaScript docs, which sort before its Python docs). The
`testsite` file holds only the test site's pages that have several versions, the
local copies used to show versioning.

## Documents with several versions

{versions}

## One line

One JSON object per line (`.jsonl`; `.jsonl.gz` is the same, gzipped):

- `id`: the document version's id, the same for the same URL and version every time
- `url`, `site`, `title`, `version`, `crawled_at`, `content_hash` (SHA-256 of the
  cleaned title and blocks)
- `blocks`: the cleaned content in page order. Each block has a `type` (`heading`,
  `paragraph`, `list`, `code`, `table`) and the `heading_path` it sits under; tables keep
  their `headers` and `rows`
- `site_fields`: what the site's pages state clearly (MDN: `section`, `last_modified`;
  Python docs: `module`, `docs_version`; DevDocs: `doc_slug`, `doc_version`)
- `links`: the article's links (`target_url`, `text`)
- `page_removed_at`: when the page was found gone, or `null`

Every line was checked against the `CleanDocument` schema before it was written. Content
licences per site are in `docs/compliance.md`.
""",
        encoding="utf-8",
        newline="\n",
    )


def _sample_pages(session: Session, site: Site, per_site: int | None) -> set[int]:
    if per_site is None:
        return set()
    has_document = select(Document.page_id).distinct()
    query = (
        select(Page.id)
        .where(Page.site == site, Page.id.in_(has_document))
        .order_by(Page.url)
        .limit(per_site)
    )
    return set(session.execute(query).scalars())


def _multi_version_pages(session: Session, site: Site) -> set[int]:
    query = (
        select(Document.page_id)
        .join(Page, Page.id == Document.page_id)
        .where(Page.site == site)
        .group_by(Document.page_id)
        .having(func.count() > 1)
    )
    return set(session.execute(query).scalars())


def _documents(session: Session, page_ids: set[int]) -> list[tuple[Page, Document]]:
    query = (
        select(Page, Document)
        .join(Document, Document.page_id == Page.id)
        .where(Page.id.in_(page_ids))
        .order_by(Page.url, Document.version)
    )
    return [(row.Page, row.Document) for row in session.execute(query)]


def _links(session: Session, document: Document) -> list[tuple[str, str]]:
    query = (
        select(Link.target_url, Link.text).where(Link.document_id == document.id).order_by(Link.id)
    )
    return [(row.target_url, row.text) for row in session.execute(query)]


def _validated(page: Page, document: Document) -> CleanDocument:
    """The stored version, checked against the schema again before it leaves the database."""
    return CleanDocument.model_validate(
        {
            "id": document.id,
            "url": page.url,
            "site": page.site,
            "title": document.title,
            "blocks": document.blocks,
            "content_hash": document.content_hash,
            "crawled_at": document.crawled_at,
            "version": document.version,
            "site_fields": document.site_fields,
        }
    )


def _size(path: Path) -> str:
    size = path.stat().st_size
    return f"{size / 1024 / 1024:.1f} MB" if size >= 1024 * 1024 else f"{size / 1024:.0f} KB"


def _gzip(path: Path) -> Path:
    zipped = path.with_suffix(".jsonl.gz")
    with path.open("rb") as source, gzip.open(zipped, "wb") as target:
        target.writelines(source)
    path.unlink()
    return zipped


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m docs_crawler.export_sample",
        description="Export a sample of each crawled site as JSON lines.",
    )
    parser.add_argument(
        "--per-site", type=int, default=120, help="pages per real site (default 120)"
    )
    parser.add_argument("--out", type=Path, default=Path("export"), help="folder (default export/)")
    args = parser.parse_args(argv)
    if args.per_site < 1:
        parser.error("--per-site must be at least 1")
    args.out.mkdir(parents=True, exist_ok=True)
    session_factory = create_session_factory(create_db_engine(get_settings().database_url))
    with session_factory() as session:
        exports = [export_site(session, site, args.out, args.per_site) for site in REAL_SITES]
        exports.append(export_site(session, "testsite", args.out, None))
    write_readme(args.out, exports, args.per_site)
    for item in exports:
        print(f"{item.site}: {item.documents} documents from {item.pages} pages -> {item.path}")


if __name__ == "__main__":
    main()
