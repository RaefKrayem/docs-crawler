"""Writing facts into the knowledge graph tables (migration 0008), with their evidence."""

import hashlib
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from docs_crawler.db.models import Chunk, KgAlias, KgEdge, KgEvidence, KgNode
from docs_crawler.db.repository import save_document, upsert_page
from docs_crawler.graph.keys import node_ref
from docs_crawler.graph.site_facts import store_site_facts
from docs_crawler.graph.store import (
    EdgeMention,
    EdgeRuleError,
    NodeMention,
    delete_chunk_evidence,
    store_facts,
)
from docs_crawler.processing.blocks import Block, ParagraphBlock
from docs_crawler.processing.hashing import content_hash
from docs_crawler.processing.schema import CleanDocument, document_id

pytestmark = pytest.mark.integration

LOADS = node_ref("Function", "json.loads", "python")
DECODE_ERROR = node_ref("Class", "json.JSONDecodeError", "python")
SPAN = "If the data being deserialized is not a valid JSON document, a JSONDecodeError"


def save_chunk(session: Session, words: str = SPAN) -> Chunk:
    """A section chunk of a new python_docs document no other test uses."""
    url = f"https://docs.python.org/3/test/{uuid4().hex}.html"
    page_id = upsert_page(session, site="python_docs", url=url)
    blocks: list[Block] = [ParagraphBlock(heading_path=["json"], text=words)]
    document = CleanDocument(
        id=document_id(url, 1),
        url=url,
        site="python_docs",
        title="json",
        blocks=blocks,
        content_hash=content_hash("json", blocks),
        crawled_at=datetime(2026, 12, 12, tzinfo=UTC),
        version=1,
        site_fields={"module": "json", "docs_version": "3.15.2"},
    )
    save_document(session, page_id, document)
    chunk = Chunk(
        document_id=document.id,
        page_id=page_id,
        version=1,
        site="python_docs",
        url=url,
        chunker="section",
        position=0,
        heading_path=["json"],
        text=words,
        text_hash=hashlib.sha256(words.encode()).hexdigest(),
        token_estimate=20,
    )
    session.add(chunk)
    session.flush()
    return chunk


def raises_edge(strength: int = 9) -> EdgeMention:
    return EdgeMention(
        "RAISES",
        LOADS,
        DECODE_ERROR,
        SPAN,
        props={"condition": "the input is not valid JSON"},
        description="json.loads raises JSONDecodeError on invalid input.",
        strength=strength,
    )


def node_id(session: Session, type_: str, key: str) -> int:
    return session.execute(
        select(KgNode.id).where(KgNode.type == type_, KgNode.key == key)
    ).scalar_one()


def evidence_count(session: Session, chunk: Chunk) -> int:
    return session.scalar(select(func.count()).where(KgEvidence.chunk_id == chunk.id)) or 0


def test_an_edge_is_stored_with_its_ends_aliases_and_evidence(session: Session) -> None:
    chunk = save_chunk(session)
    mention = NodeMention(LOADS, "json.loads()", "json.loads(s)", "Parses a JSON string.")

    store_facts(session, chunk, [mention], [raises_edge()])

    # Only this chunk's rows: the database may also hold real facts about json.loads.
    loads = node_id(session, "Function", "python:json.loads")
    aliases = set(session.scalars(select(KgAlias.alias).where(KgAlias.node_id == loads)))
    assert {"json.loads", "json.loads()"} <= aliases
    [proof] = session.scalars(
        select(KgEvidence).where(KgEvidence.chunk_id == chunk.id, KgEvidence.edge_id.is_not(None))
    ).all()
    edge = session.get_one(KgEdge, proof.edge_id)
    decode_error = node_id(session, "Class", DECODE_ERROR.key)
    assert (edge.type, edge.src_id, edge.dst_id) == ("RAISES", loads, decode_error)
    assert edge.props == {"condition": "the input is not valid JSON"}
    assert (proof.document_version, proof.source_url) == (1, chunk.url)
    assert (proof.span, proof.strength) == (SPAN, 9)
    node_proof = session.scalars(
        select(KgEvidence).where(KgEvidence.node_id == loads, KgEvidence.chunk_id == chunk.id)
    ).one()
    assert (node_proof.span, node_proof.description) == ("json.loads(s)", "Parses a JSON string.")


def test_the_same_fact_from_two_chunks_is_one_edge_with_two_proofs(session: Session) -> None:
    first, second = save_chunk(session), save_chunk(session)

    store_facts(session, first, [], [raises_edge(9)])
    store_facts(session, second, [], [raises_edge(7)])

    ours = select(KgEvidence).where(
        KgEvidence.chunk_id.in_([first.id, second.id]), KgEvidence.edge_id.is_not(None)
    )
    proofs = session.scalars(ours).all()
    assert len({proof.edge_id for proof in proofs}) == 1
    assert sorted(proof.strength for proof in proofs if proof.strength is not None) == [7, 9]


def test_extracting_a_chunk_again_gives_the_same_rows(session: Session) -> None:
    chunk = save_chunk(session)
    store_facts(session, chunk, [], [raises_edge()])
    before = evidence_count(session, chunk)

    store_facts(session, chunk, [], [raises_edge()])  # a job that runs twice
    assert evidence_count(session, chunk) == before

    delete_chunk_evidence(session, chunk.id)
    assert evidence_count(session, chunk) == 0
    store_facts(session, chunk, [], [raises_edge()])
    assert evidence_count(session, chunk) == before


def test_site_facts_give_module_version_and_their_language(session: Session) -> None:
    chunk = save_chunk(session)

    store_site_facts(session, chunk, {"module": "json", "docs_version": "3.15.2"})

    json_module = node_id(session, "Module", "python:json")
    version = node_id(session, "Version", "python:3.15")
    python = node_id(session, "Language", "python")
    part_of = session.execute(
        select(KgEdge.src_id).where(KgEdge.type == "PART_OF", KgEdge.dst_id == python)
    ).scalars()
    assert {json_module, version} <= set(part_of)
    # Facts made by code have evidence, but no LLM description or strength.
    proofs = session.scalars(select(KgEvidence).where(KgEvidence.chunk_id == chunk.id)).all()
    assert proofs
    assert all(p.strength is None and p.description is None for p in proofs)


def test_a_dotted_module_is_defined_in_its_parent(session: Session) -> None:
    chunk = save_chunk(session)
    store_facts(session, chunk, [NodeMention(node_ref("Module", "os.path", "python"), "", "x")], [])

    parent = node_id(session, "Module", "python:os")
    child = node_id(session, "Module", "python:os.path")
    assert session.scalar(
        select(func.count()).where(
            KgEdge.type == "DEFINED_IN", KgEdge.src_id == child, KgEdge.dst_id == parent
        )
    )


def test_edges_the_ontology_forbids_are_refused(session: Session) -> None:
    chunk = save_chunk(session)
    module = node_ref("Module", "json", "python")
    with pytest.raises(EdgeRuleError):
        store_facts(session, chunk, [], [EdgeMention("RAISES", LOADS, module, SPAN)])
    with pytest.raises(EdgeRuleError):
        store_facts(
            session, chunk, [], [EdgeMention("INHERITS_FROM", DECODE_ERROR, DECODE_ERROR, SPAN)]
        )


def test_a_refused_edge_writes_nothing_of_the_call(session: Session) -> None:
    chunk = save_chunk(session)
    module = node_ref("Module", "json", "python")
    good = NodeMention(LOADS, "json.loads", SPAN)
    with pytest.raises(EdgeRuleError):
        store_facts(session, chunk, [good], [EdgeMention("RAISES", LOADS, module, SPAN)])

    written = select(func.count()).where(KgEvidence.chunk_id == chunk.id)
    assert session.scalar(written) == 0
