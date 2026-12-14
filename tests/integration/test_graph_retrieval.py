"""Graph retrieval and the graph API on a small graph.

load RAISES DecodeError INHERITS_FROM BaseError INHERITS_FROM RootError, each fact on its
own page, and another function that also raises BaseError. Names start with a fresh module
name, so no real node is involved.
"""

import hashlib
import math
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session

from docs_crawler.db.models import EMBED_DIM, Chunk, KgNode
from docs_crawler.db.repository import save_document, upsert_page
from docs_crawler.graph.keys import NodeRef, node_ref
from docs_crawler.graph.ontology import EdgeType
from docs_crawler.graph.retrieval import (
    fact_lines,
    find_start_nodes,
    graph_context,
    neighborhood,
    search_nodes,
)
from docs_crawler.graph.store import EdgeMention, store_facts
from docs_crawler.processing.blocks import Block, ParagraphBlock
from docs_crawler.processing.hashing import content_hash
from docs_crawler.processing.schema import CleanDocument, document_id

pytestmark = pytest.mark.integration

RELATIONS = ["RAISES", "INHERITS_FROM"]


def axis(weight: float) -> list[float]:
    """A length-1 vector at cosine `weight` from QUESTION."""
    vector = [0.0] * EMBED_DIM
    vector[0], vector[1] = weight, math.sqrt(1 - weight**2)
    return vector


QUESTION = axis(1.0)


def save_chunk(session: Session, text: str, embedding: list[float]) -> Chunk:
    """A current section chunk of a new python_docs page."""
    url = f"https://docs.python.org/3/test/{uuid4().hex}.html"
    page_id = upsert_page(session, site="python_docs", url=url)
    blocks: list[Block] = [ParagraphBlock(heading_path=["test"], text=text)]
    document = CleanDocument(
        id=document_id(url, 1),
        url=url,
        site="python_docs",
        title="test",
        blocks=blocks,
        content_hash=content_hash("test", blocks),
        crawled_at=datetime(2026, 12, 13, tzinfo=UTC),
        version=1,
        site_fields={},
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
        text=text,
        text_hash=hashlib.sha256(text.encode()).hexdigest(),
        token_estimate=10,
        embedding=embedding,
    )
    session.add(chunk)
    session.flush()
    return chunk


class Chain:
    """The test graph; `chunks` maps a fact's name to the chunk that states it."""

    def __init__(self, session: Session) -> None:
        module = f"m{uuid4().hex[:12]}"
        self.load = node_ref("Function", f"{module}.load", "python")
        self.other = node_ref("Function", f"{module}.other", "python")
        self.decode = node_ref("Class", f"{module}.DecodeError", "python")
        self.base = node_ref("Class", f"{module}.BaseError", "python")
        self.root = node_ref("Class", f"{module}.RootError", "python")
        self.chunks = {
            "raises": self.fact(session, "RAISES", self.load, self.decode, 0.9),
            "decode": self.fact(session, "INHERITS_FROM", self.decode, self.base, 0.8),
            "base": self.fact(session, "INHERITS_FROM", self.base, self.root, 0.8),
            # Closer to the question than the chain, but reached backwards from BaseError.
            "other": self.fact(session, "RAISES", self.other, self.base, 0.95),
        }

    @staticmethod
    def fact(
        session: Session, type_: EdgeType, source: NodeRef, target: NodeRef, closeness: float
    ) -> Chunk:
        span = f"{source.name} {type_} {target.name}"
        chunk = save_chunk(session, span, axis(closeness))
        store_facts(session, chunk, [], [EdgeMention(type_, source, target, span, strength=9)])
        return chunk


@pytest.fixture
def chain(session: Session) -> Chain:
    return Chain(session)


def node_id(session: Session, ref: NodeRef) -> int:
    found = session.query(KgNode).filter_by(type=ref.type, key=ref.key).one()
    return found.id


def test_a_name_is_found_exactly_or_by_its_likeness(session: Session, chain: Chain) -> None:
    load = node_id(session, chain.load)
    assert find_start_nodes(session, [chain.load.name]) == [load]
    assert find_start_nodes(session, [chain.load.name.upper()]) == [load]  # any case
    typo = find_start_nodes(session, [chain.load.name.replace("load", "lod")])
    assert typo[0] == load  # the closest first; the module's other names are alike too
    assert find_start_nodes(session, ["   "]) == []


def test_the_walk_follows_the_chain_three_hops_and_cites_every_hop(
    session: Session, chain: Chain
) -> None:
    context = graph_context(session, [node_id(session, chain.load)], RELATIONS, QUESTION)

    chunks = chain.chunks
    assert context.chunk_ids[:3] == [chunks["raises"].id, chunks["decode"].id, chunks["base"].id]
    numbers = {chunk_id: n for n, chunk_id in enumerate(context.chunk_ids, start=1)}
    load, decode, base, root = (
        chain.load.name,
        chain.decode.name,
        chain.base.name,
        chain.root.name,
    )
    assert fact_lines(context, numbers)[:3] == [
        f'{load} (Function) RAISES {decode} (Class). source 1 says "{load} RAISES {decode}"',
        f"{decode} (Class) INHERITS_FROM {base} (Class). "
        f'source 2 says "{decode} INHERITS_FROM {base}"',
        f'{base} (Class) INHERITS_FROM {root} (Class). source 3 says "{base} INHERITS_FROM {root}"',
    ]
    starts = [node.name for node in context.subgraph.nodes if node.start]
    assert starts == [load]
    first = context.subgraph.edges[0]
    assert (first.confidence, first.proofs[0].url) == (0.9, chunks["raises"].url)


def test_a_fact_reached_backwards_comes_after_the_forward_chain(
    session: Session, chain: Chain
) -> None:
    context = graph_context(
        session, [node_id(session, chain.load)], RELATIONS, QUESTION, max_chunks=3
    )

    assert chain.chunks["other"].id not in context.chunk_ids
    assert len(context.subgraph.edges) == 3  # only the facts the chosen chunks state


def test_a_fact_whose_page_changed_is_not_used(session: Session, chain: Chain) -> None:
    session.execute(
        update(Chunk).where(Chunk.id == chain.chunks["decode"].id).values(is_current=False)
    )

    context = graph_context(session, [node_id(session, chain.load)], RELATIONS, QUESTION)

    decode = node_id(session, chain.decode)
    assert chain.chunks["decode"].id not in context.chunk_ids
    assert [edge.type for edge in context.subgraph.edges if edge.source == decode] == []


def test_a_named_class_brings_the_chunk_that_defines_it_first(
    session: Session, chain: Chain
) -> None:
    root = chain.root.name
    # The name's entry, far from the question, and a chunk that only mentions the name.
    entry = save_chunk(session, f"exception {root}(msg)\n\nRaised when it fails.", axis(0.1))
    save_chunk(session, f"Some functions raise {root} too.", axis(0.99))

    starts = [node_id(session, chain.load), node_id(session, chain.root)]
    context = graph_context(session, starts, RELATIONS, QUESTION)

    chunks = chain.chunks
    assert context.chunk_ids[:4] == [
        entry.id,  # load has no entry line, only the line of the fact it states
        chunks["raises"].id,
        chunks["decode"].id,
        chunks["base"].id,
    ]


def test_an_entry_with_a_kind_word_wins_over_a_line_of_example_code(
    session: Session, chain: Chain
) -> None:
    base = chain.base.name
    example = save_chunk(session, f"Example:\n{base}(1)\nprints 1", axis(0.99))
    entry = save_chunk(session, f"exception {base}\n\nThe base class.", axis(0.2))

    context = graph_context(session, [node_id(session, chain.base)], RELATIONS, QUESTION)

    assert context.chunk_ids[0] == entry.id
    assert example.id not in context.chunk_ids


def test_no_start_node_finds_nothing(session: Session) -> None:
    context = graph_context(session, [], RELATIONS, QUESTION)
    assert (context.chunk_ids, context.subgraph.edges) == ([], [])


def test_a_node_search_puts_the_exact_name_first(session: Session, chain: Chain) -> None:
    module = chain.load.name.split(".")[0]
    found = [node.name for node in search_nodes(session, f"{module}.", limit=10)]
    assert sorted(found) == sorted(
        ref.name for ref in (chain.load, chain.other, chain.decode, chain.base, chain.root)
    )
    assert search_nodes(session, chain.base.name, limit=1)[0].name == chain.base.name


def test_the_neighborhood_has_the_edges_up_to_the_depth(session: Session, chain: Chain) -> None:
    decode = node_id(session, chain.decode)

    one = neighborhood(session, decode, depth=1, fan_out=25)
    two = neighborhood(session, decode, depth=2, fan_out=25)

    assert {edge.type for edge in one.edges} == {"RAISES", "INHERITS_FROM"}
    assert len(one.edges) == 2  # load RAISES it, it INHERITS_FROM BaseError
    assert len(two.edges) == 4  # and BaseError's two edges
    for edge in one.edges:
        [proof] = edge.proofs
        assert chain.decode.name in proof.span
        assert proof.strength == 9


# --- the API ---


def test_the_api_finds_a_node_and_shows_its_neighbors(viewer: TestClient, chain: Chain) -> None:
    found = viewer.get("/api/graph/nodes", params={"q": chain.decode.name, "limit": 1}).json()
    assert [(node["name"], node["type"]) for node in found] == [(chain.decode.name, "Class")]

    response = viewer.get(f"/api/graph/nodes/{found[0]['id']}/neighbors", params={"depth": 2})

    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["edges"]) == 4
    assert {node["name"] for node in body["nodes"] if node["start"]} == {chain.decode.name}
    proof = body["edges"][0]["proofs"][0]
    assert (proof["strength"], proof["url"].startswith("https://docs.python.org/3/test/")) == (
        9,
        True,
    )


def test_the_api_checks_the_node_and_the_depth(viewer: TestClient) -> None:
    assert viewer.get("/api/graph/nodes/999999999999/neighbors").status_code == 404
    assert viewer.get("/api/graph/nodes/1/neighbors", params={"depth": 3}).status_code == 422
    assert viewer.get("/api/graph/nodes", params={"q": ""}).status_code == 422


def test_the_graph_api_needs_a_login(viewer: TestClient) -> None:
    viewer.cookies.clear()
    assert viewer.get("/api/graph/nodes", params={"q": "json"}).status_code == 401
    assert viewer.get("/api/graph/nodes/1/neighbors").status_code == 401
