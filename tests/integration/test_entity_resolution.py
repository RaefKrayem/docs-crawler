"""Entity resolution: a short name on its module's page joins the node with the full name."""

import hashlib
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from docs_crawler.db.models import Chunk, KgAlias, KgEdge, KgEvidence, KgMerge, KgNode
from docs_crawler.db.repository import save_document, upsert_page
from docs_crawler.graph.keys import NodeRef, node_ref
from docs_crawler.graph.resolution import log_rule_one, resolve_short_names
from docs_crawler.graph.store import EdgeMention, NodeMention, store_facts
from docs_crawler.processing.blocks import Block, ParagraphBlock
from docs_crawler.processing.hashing import content_hash
from docs_crawler.processing.schema import CleanDocument, document_id

pytestmark = pytest.mark.integration

SPAN = "Deserialize s to a Python object."


@pytest.fixture
def module() -> str:
    """A module name no real page and no other test uses."""
    return f"m{uuid4().hex[:12]}"


@pytest.fixture
def short() -> str:
    """A short name no real page uses, so only the test's chunks mention its node."""
    return f"load_{uuid4().hex[:12]}"


def save_chunk(session: Session, module: str | None) -> Chunk:
    """A section chunk of a new python_docs page of `module` (no module field if None)."""
    url = f"https://docs.python.org/3/test/{uuid4().hex}.html"
    page_id = upsert_page(session, site="python_docs", url=url)
    blocks: list[Block] = [ParagraphBlock(heading_path=["test"], text=SPAN)]
    document = CleanDocument(
        id=document_id(url, 1),
        url=url,
        site="python_docs",
        title="test",
        blocks=blocks,
        content_hash=content_hash("test", blocks),
        crawled_at=datetime(2026, 12, 13, tzinfo=UTC),
        version=1,
        site_fields={"module": module} if module else {},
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
        heading_path=["test"],
        text=SPAN,
        text_hash=hashlib.sha256(SPAN.encode()).hexdigest(),
        token_estimate=10,
    )
    session.add(chunk)
    session.flush()
    return chunk


def function(name: str) -> NodeRef:
    return node_ref("Function", name, "python")


def error(name: str) -> NodeRef:
    return node_ref("Class", name, "python")


def mention(session: Session, chunk: Chunk, *nodes: NodeRef) -> None:
    store_facts(session, chunk, [NodeMention(node, node.name, SPAN) for node in nodes], [])


def raises(session: Session, chunk: Chunk, source: NodeRef, target: NodeRef) -> None:
    store_facts(session, chunk, [], [EdgeMention("RAISES", source, target, SPAN, strength=8)])


def node(session: Session, ref: NodeRef) -> KgNode | None:
    return session.execute(
        select(KgNode).where(KgNode.type == ref.type, KgNode.key == ref.key)
    ).scalar_one_or_none()


def evidence_of(session: Session, chunk: Chunk, ref: NodeRef) -> int:
    found = node(session, ref)
    assert found is not None
    query = select(func.count()).where(
        KgEvidence.chunk_id == chunk.id, KgEvidence.node_id == found.id
    )
    return session.scalar(query) or 0


def edges_between(session: Session, source: NodeRef, target: NodeRef) -> list[int]:
    """Evidence counts of the RAISES edges from `source` to `target`."""
    src, dst = node(session, source), node(session, target)
    if src is None or dst is None:
        return []
    return list(
        session.scalars(
            select(func.count(KgEvidence.id))
            .select_from(KgEdge)
            .outerjoin(KgEvidence, KgEvidence.edge_id == KgEdge.id)
            .where(KgEdge.type == "RAISES", KgEdge.src_id == src.id, KgEdge.dst_id == dst.id)
            .group_by(KgEdge.id)
        )
    )


def test_a_short_name_on_its_module_page_joins_the_full_name(
    session: Session, module: str, short: str
) -> None:
    full, decode_error = function(f"{module}.{short}"), error(f"{module}.DecodeError")
    mention(session, save_chunk(session, module), full)
    chunk = save_chunk(session, module)
    raises(session, chunk, function(short), decode_error)

    result = resolve_short_names(session, [chunk.id])

    assert (result.moved, result.edges_moved, result.nodes_deleted) == (1, 1, 1)
    assert node(session, function(short)) is None
    assert evidence_of(session, chunk, full) == 1
    assert edges_between(session, full, decode_error) == [1]
    full_id = node(session, full).id  # type: ignore[union-attr]  # asserted above
    aliases = set(session.scalars(select(KgAlias.alias).where(KgAlias.node_id == full_id)))
    assert short in aliases
    logged = session.execute(
        select(KgMerge.rule, KgMerge.alias, KgMerge.from_key, KgMerge.chunk_id).where(
            KgMerge.into_node_id == full_id
        )
    ).all()
    assert [tuple(row) for row in logged] == [(2, short, f"python:{short}", chunk.id)]


def test_the_move_is_per_chunk_so_other_pages_keep_the_short_name(
    session: Session, module: str
) -> None:
    full = function(f"{module}.loads")
    mention(session, save_chunk(session, module), full)
    on_module_page = save_chunk(session, module)
    elsewhere = save_chunk(session, None)
    short = function("loads")
    mention(session, on_module_page, short)
    mention(session, elsewhere, short)

    result = resolve_short_names(session, [on_module_page.id, elsewhere.id])

    assert (result.moved, result.nodes_deleted) == (1, 0)
    assert evidence_of(session, elsewhere, short) == 1
    assert evidence_of(session, on_module_page, full) == 1


def test_a_page_without_a_module_uses_the_modules_its_chunk_names(
    session: Session, module: str, short: str
) -> None:
    full = error(f"{module}.{short}")
    mention(session, save_chunk(session, module), full)
    chunk = save_chunk(session, None)  # like asyncio-task.html: no module field
    store_facts(
        session,
        chunk,
        [],
        [EdgeMention("RETURNS", function(f"{module}.create"), error(short), SPAN)],
    )

    result = resolve_short_names(session, [chunk.id])

    assert (result.moved, result.edges_moved) == (1, 1)
    assert evidence_of(session, chunk, full) == 1


def test_a_python_builtin_name_is_never_moved(session: Session, module: str) -> None:
    mention(session, save_chunk(session, module), function(f"{module}.open"))
    chunk = save_chunk(session, module)
    mention(session, chunk, function("open"))

    assert resolve_short_names(session, [chunk.id]).moved == 0
    assert evidence_of(session, chunk, function("open")) == 1


def test_a_name_two_classes_of_the_module_share_is_left_alone(
    session: Session, module: str
) -> None:
    first, second = function(f"{module}.Reader.fetch"), function(f"{module}.Writer.fetch")
    mention(session, save_chunk(session, module), first, second)
    chunk = save_chunk(session, module)
    mention(session, chunk, function("fetch"))

    result = resolve_short_names(session, [chunk.id])

    assert (result.moved, result.ambiguous) == (0, 1)
    assert evidence_of(session, chunk, function("fetch")) == 1


def test_an_edge_that_would_join_a_node_to_itself_is_dropped(
    session: Session, module: str, short: str
) -> None:
    full = error(f"{module}.{short}")
    mention(session, save_chunk(session, module), full)
    chunk = save_chunk(session, module)
    store_facts(session, chunk, [], [EdgeMention("INHERITS_FROM", error(short), full, SPAN)])

    resolve_short_names(session, [chunk.id])

    full_id = node(session, full).id  # type: ignore[union-attr]  # mentioned above
    assert session.scalar(select(func.count()).where(KgEdge.src_id == full_id)) == 0
    assert node(session, error(short)) is None


def test_resolving_again_moves_nothing(session: Session, module: str) -> None:
    mention(session, save_chunk(session, module), function(f"{module}.loads"))
    chunk = save_chunk(session, module)
    raises(session, chunk, function("loads"), error(f"{module}.DecodeError"))
    resolve_short_names(session, [chunk.id])

    assert resolve_short_names(session, [chunk.id]).moved == 0
    assert session.scalar(select(func.count()).where(KgMerge.chunk_id == chunk.id)) == 1


def test_rule_one_logs_the_names_joined_by_their_key(session: Session, module: str) -> None:
    full = function(f"{module}.loads")
    store_facts(
        session, save_chunk(session, module), [NodeMention(full, f"{module}.loads()", SPAN)], []
    )

    assert log_rule_one(session) >= 1
    assert log_rule_one(session) == 0  # logged once

    full_id = node(session, full).id  # type: ignore[union-attr]  # just stored
    logged = session.execute(
        select(KgMerge.rule, KgMerge.alias, KgMerge.chunk_id).where(KgMerge.into_node_id == full_id)
    ).all()
    assert [tuple(row) for row in logged] == [(1, f"{module}.loads()", None)]
