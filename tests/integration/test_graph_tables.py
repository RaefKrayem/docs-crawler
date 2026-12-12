"""The knowledge graph tables (migration 0008): their constraints, written as raw SQL."""

from collections.abc import Mapping
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from docs_crawler.db.repository import save_document, upsert_page
from docs_crawler.processing.blocks import Block, ParagraphBlock
from docs_crawler.processing.hashing import content_hash
from docs_crawler.processing.schema import CleanDocument, document_id

pytestmark = pytest.mark.integration


def insert(session: Session, sql: str, values: Mapping[str, object]) -> int:
    return int(session.execute(text(sql + " RETURNING id"), values).scalar_one())


@pytest.fixture
def ids(session: Session) -> dict[str, object]:
    """A document, its chunk, two nodes and an edge between them."""
    url = f"https://docs.python.org/3/test/{uuid4().hex}.html"
    page_id = upsert_page(session, site="python_docs", url=url)
    blocks: list[Block] = [ParagraphBlock(heading_path=["json"], text="json.loads raises.")]
    document = CleanDocument(
        id=document_id(url, 1),
        url=url,
        site="python_docs",
        title="json",
        blocks=blocks,
        content_hash=content_hash("json", blocks),
        crawled_at=datetime(2026, 12, 12, tzinfo=UTC),
        version=1,
        site_fields={},
    )
    save_document(session, page_id, document)
    chunk = insert(
        session,
        "INSERT INTO chunks (document_id, page_id, version, site, url, chunker, position, "
        "heading_path, text, text_hash, token_estimate) VALUES (:doc, :page, 1, "
        "'python_docs', :url, 'section', 0, '[]', 'json.loads raises.', repeat('a', 64), 5)",
        {"doc": document.id, "page": page_id, "url": url},
    )
    key = uuid4().hex
    node = "INSERT INTO kg_node (type, key, name) VALUES (:type, :key, 'x')"
    loads = insert(session, node, {"type": "Function", "key": f"python:{key}.loads"})
    error = insert(session, node, {"type": "Class", "key": f"python:{key}.Error"})
    edge = insert(
        session,
        "INSERT INTO kg_edge (type, src_id, dst_id) VALUES ('RAISES', :src, :dst)",
        {"src": loads, "dst": error},
    )
    return {"node": loads, "edge": edge, "doc": document.id, "chunk": chunk, "url": url}


def evidence(columns: str, values: str) -> str:
    return (
        f"INSERT INTO kg_evidence ({columns}, document_id, document_version, chunk_id, "
        f"source_url, span) VALUES ({values}, :doc, 1, :chunk, :url, 'x')"
    )


def test_evidence_for_a_node_and_for_an_edge_is_accepted(
    session: Session, ids: dict[str, object]
) -> None:
    insert(session, evidence("node_id", ":node"), ids)
    insert(session, evidence("edge_id, strength", ":edge, 7"), ids)


@pytest.mark.parametrize(
    ("columns", "values"),
    [
        ("node_id, edge_id", ":node, :edge"),  # both
        ("node_id, edge_id", "NULL, NULL"),  # neither
        ("node_id, strength", ":node, 5"),  # a strength on a node
        ("edge_id, strength", ":edge, 11"),  # a strength above 10
    ],
)
def test_the_evidence_checks_reject_bad_rows(
    session: Session, ids: dict[str, object], columns: str, values: str
) -> None:
    with pytest.raises(IntegrityError), session.begin_nested():
        session.execute(text(evidence(columns, values)), ids)


def test_a_chunk_proves_a_node_once(session: Session, ids: dict[str, object]) -> None:
    insert(session, evidence("node_id", ":node"), ids)
    with pytest.raises(IntegrityError), session.begin_nested():
        insert(session, evidence("node_id", ":node"), ids)


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO kg_node (type, key, name) VALUES ('Person', 'k', 'x')",
        "INSERT INTO kg_edge (type, src_id, dst_id) VALUES ('KNOWS', :node, :edge)",
        "INSERT INTO kg_edge (type, src_id, dst_id) VALUES ('RAISES', :node, :node)",
    ],
)
def test_unknown_types_and_self_edges_are_refused(
    session: Session, ids: dict[str, object], sql: str
) -> None:
    with pytest.raises(IntegrityError), session.begin_nested():
        session.execute(text(sql), ids)


def test_deleting_a_node_removes_its_edges_aliases_and_evidence(
    session: Session, ids: dict[str, object]
) -> None:
    session.execute(text("INSERT INTO kg_alias (node_id, alias) VALUES (:node, 'loads')"), ids)
    insert(session, evidence("edge_id", ":edge"), ids)

    session.execute(text("DELETE FROM kg_node WHERE id = :node"), ids)

    for table, column in (("kg_alias", "node_id"), ("kg_edge", "id"), ("kg_evidence", "edge_id")):
        target = ids["edge"] if column != "node_id" else ids["node"]
        count = session.execute(
            text(f"SELECT count(*) FROM {table} WHERE {column} = :id"), {"id": target}
        ).scalar_one()
        assert count == 0, table
