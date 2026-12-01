import json
from datetime import UTC, datetime
from typing import get_args

from docs_crawler.export_sample import REAL_SITES, export_line
from docs_crawler.processing.blocks import Block, HeadingBlock, TableBlock
from docs_crawler.processing.clean import Site
from docs_crawler.processing.hashing import content_hash
from docs_crawler.processing.schema import CleanDocument, document_id

URL = "https://docs.python.org/3/library/json.html"
WHEN = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def document() -> CleanDocument:
    blocks: list[Block] = [
        HeadingBlock(heading_path=["json"], level=1, text="json"),
        TableBlock(
            heading_path=["json"],
            caption=None,
            headers=["JSON", "Python"],
            rows=[["object", "dict"]],
        ),
    ]
    return CleanDocument(
        id=document_id(URL, 2),
        url=URL,
        site="python_docs",
        title="json",
        blocks=blocks,
        content_hash=content_hash("json", blocks),
        crawled_at=WHEN,
        version=2,
        site_fields={"module": "json"},
    )


def test_a_line_holds_the_schema_fields_links_and_removed_date() -> None:
    line = export_line(
        document(), [("https://docs.python.org/3/library/pickle.html", "pickle")], None
    )
    record = json.loads(line)

    assert set(record) == {*CleanDocument.model_fields, "links", "page_removed_at"}
    assert record["links"] == [
        {"target_url": "https://docs.python.org/3/library/pickle.html", "text": "pickle"}
    ]
    assert record["page_removed_at"] is None
    assert record["blocks"][1]["rows"] == [["object", "dict"]]


def test_a_line_reads_back_as_the_same_document() -> None:
    record = json.loads(export_line(document(), [], WHEN))
    del record["links"], record["page_removed_at"]
    assert CleanDocument.model_validate(record) == document()


def test_the_removed_date_is_iso_8601() -> None:
    record = json.loads(export_line(document(), [], WHEN))
    assert record["page_removed_at"] == "2026-12-01T12:00:00+00:00"


def test_every_site_is_exported() -> None:
    assert {*REAL_SITES, "testsite"} == set(get_args(Site))
