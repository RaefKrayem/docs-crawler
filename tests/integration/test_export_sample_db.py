import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from docs_crawler.crawler.links import Link
from docs_crawler.db.repository import save_document, save_links, upsert_page
from docs_crawler.export_sample import export_site, write_readme
from docs_crawler.processing.blocks import Block, ParagraphBlock
from docs_crawler.processing.hashing import content_hash
from docs_crawler.processing.schema import CleanDocument, document_id

pytestmark = pytest.mark.integration


def store(session: Session, page_id: int, url: str, version: int, text: str) -> CleanDocument:
    blocks: list[Block] = [ParagraphBlock(heading_path=["t"], text=text)]
    document = CleanDocument(
        id=document_id(url, version),
        url=url,
        site="devdocs",
        title="t",
        blocks=blocks,
        content_hash=content_hash("t", blocks),
        crawled_at=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        version=version,
        site_fields={"doc_slug": "python"},
    )
    assert save_document(session, page_id, document)
    return document


def test_a_page_with_two_versions_is_exported_with_both_in_order(
    session: Session, tmp_path: Path
) -> None:
    url = f"https://devdocs.io/python~3.15/{uuid4().hex}"
    page_id = upsert_page(session, site="devdocs", url=url)
    store(session, page_id, url, 1, "Old text.")
    newest = store(session, page_id, url, 2, "New text.")
    save_links(session, newest.id, [Link(target_url="https://devdocs.io/javascript/", text="js")])

    result = export_site(session, "devdocs", tmp_path, per_site=None)  # multi-version pages

    lines = [json.loads(line) for line in result.path.read_text(encoding="utf-8").splitlines()]
    ours = [line for line in lines if line["url"] == url]
    assert [line["version"] for line in ours] == [1, 2]
    assert ours[1]["links"] == [{"target_url": "https://devdocs.io/javascript/", "text": "js"}]
    assert ours[0]["blocks"] != ours[1]["blocks"]
    assert result.multi_version[url] == 2
    for line in lines:  # every line still passes the schema
        CleanDocument.model_validate(
            {k: v for k, v in line.items() if k in CleanDocument.model_fields}
        )


def test_the_readme_lists_the_counts_and_the_multi_version_documents(
    session: Session, tmp_path: Path
) -> None:
    url = f"https://devdocs.io/python~3.15/{uuid4().hex}"
    page_id = upsert_page(session, site="devdocs", url=url)
    store(session, page_id, url, 1, "One.")
    store(session, page_id, url, 2, "Two.")

    write_readme(tmp_path, [export_site(session, "devdocs", tmp_path, per_site=None)], 120)

    readme = (tmp_path / "README.md").read_text(encoding="utf-8")
    assert "| `devdocs` | `devdocs.jsonl` |" in readme
    assert f"- `{url}`: versions 1 to 2" in readme
