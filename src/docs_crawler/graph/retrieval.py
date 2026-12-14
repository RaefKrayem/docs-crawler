"""Graph retrieval: the facts and source chunks a graph-mode answer is built from.

1. A structured LLM call names the entities the question is about and the edge types its
   answer needs (`GraphQuestion`).
2. Each name is looked up in the aliases: exact first, then by trigram similarity.
3. A `WITH RECURSIVE` walk follows edges from those nodes, up to 3 hops, in both
   directions. From each node it takes only the FAN_OUT most relevant edges (the wanted
   types first, then outgoing ones, then the strongest), so a hub like `ValueError`
   (hundreds of edges) cannot flood the walk. It never goes through a Language node: PART_OF
   edges are not followed (graph/ontology.md).
4. The facts are ranked (wanted types, then on a forward chain, then nearer) and capped. A
   fact is on a forward chain when every edge from the start to it was followed from its
   source to its target: "the base class of what json.loads raises" is json.loads -RAISES->
   JSONDecodeError -INHERITS_FROM-> ValueError, not the other functions that raise
   ValueError.
   Within a hop, facts keep the order of the paths that reached them, so the edges
   from the best edge of hop 1 come first in hop 2.
5. The best evidence chunk of each fact (strongest, then closest to the question) becomes a
   source, taking the hops in turn, so the last hop of a chain is cited too. Within a hop,
   the facts of the wanted types on a forward chain come first, and among them the chunks
   closest to the question: the walk knows the edges, the vector knows the question.
   The subgraph is the facts those chunks prove: exactly what the model is shown.
6. Before them come the chunks that define the classes and functions the question names:
   the line that opens the entry ("exception OSError", "json.loads(s, ...)"). An edge
   says what a thing raises or inherits from, never what it is or when it is raised, so
   without them the last step of a chain ("..., and when is that exception raised?")
   reached the model only when search happened to find it.
"""

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from pydantic import BaseModel, ConfigDict
from sqlalchemy import ColumnElement, Float, case, cast, func, null, or_, select, text
from sqlalchemy.orm import Session

from docs_crawler.db.models import Chunk, KgAlias, KgEdge, KgEvidence, KgNode
from docs_crawler.graph.checks import collapse
from docs_crawler.graph.extraction import EXTRACTED_CHUNKER
from docs_crawler.graph.ontology import EdgeType
from docs_crawler.processing.clean import Site
from docs_crawler.prompts import load_prompt
from docs_crawler.rag.search import LANGUAGE, HybridHit

HOPS: Final = 3
FAN_OUT: Final = 8  # edges followed from each node
MAX_FACTS: Final = 25
EVIDENCE_CHUNKS: Final = 6
DEFINITIONS: Final = 3  # of the EVIDENCE_CHUNKS, at most this many define a named node
DEFINED_TYPES: Final = ("Class", "Function")
# The word before a name on the line that opens its entry in the Python docs.
ENTRY_KIND: Final = (
    r"(exception|class|async|coroutine|awaitable|classmethod|staticmethod|method|function) "
)
NODES_PER_NAME: Final = 3
MAX_NAMES: Final = 5
SIMILAR: Final = 0.5  # pg_trgm similarity for a name with no exact alias
PROOFS_SHOWN: Final = 3  # evidence shown per edge in a subgraph

QUESTION_PROMPT: Final = load_prompt("graph-question.v1.md")


class GraphQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entities: list[str]
    relations: list[EdgeType]


class SubgraphNode(BaseModel):
    id: int
    type: str
    key: str
    name: str
    start: bool  # where the walk started: found from a name in the question, or asked for


class EdgeProof(BaseModel):
    url: str
    span: str  # the text that states the fact
    strength: int | None  # 1-10, from the LLM; none for facts made by code


class SubgraphEdge(BaseModel):
    id: int
    type: str
    source: int  # node ids
    target: int
    props: dict[str, str]
    # The best strength / 10: how clearly the text supports the fact; none for facts made
    # by code (site fields, page structure).
    confidence: float | None
    proofs: list[EdgeProof]  # the strongest few, from current chunks


class Subgraph(BaseModel):
    nodes: list[SubgraphNode]
    edges: list[SubgraphEdge]


@dataclass(frozen=True)
class Fact:
    edge_id: int
    depth: int  # hops from the nearest start node
    wanted: bool  # one of the edge types the question needs
    chain: bool  # reached by following edges forward only, from source to target
    ranks: tuple[int, ...]  # the start's place, then each edge's place among its node's edges


@dataclass(frozen=True)
class Proof:
    edge_id: int
    chunk_id: int
    url: str
    span: str
    strength: int | None
    distance: float | None  # of the chunk to the question; none without a question vector


@dataclass(frozen=True)
class GraphContext:
    """What graph retrieval found for one question."""

    subgraph: Subgraph  # the facts proved by the chosen chunks, in rank order
    chunk_ids: list[int]  # the chosen evidence chunks, to send as sources
    proofs_of_edge: dict[int, list[Proof]]  # the proofs of each edge in the chosen chunks


def find_start_nodes(session: Session, names: Sequence[str]) -> list[int]:
    """Node ids for the names: exact alias or name first, else the closest aliases."""
    found: list[int] = []
    for name in [n.strip() for n in names if n.strip()][:MAX_NAMES]:
        # Case matters in code (`Promise` is not `promise`): any case only if no exact match.
        exact = _named(session, KgAlias.alias == name, KgNode.name == name)
        if not exact:
            lower = name.lower()
            exact = _named(
                session, func.lower(KgAlias.alias) == lower, func.lower(KgNode.name) == lower
            )
        if not exact:
            similarity = func.similarity(KgAlias.alias, name)
            exact = list(
                session.scalars(
                    select(KgAlias.node_id)
                    .where(KgAlias.alias.op("%")(name), similarity >= SIMILAR)
                    .group_by(KgAlias.node_id)
                    .order_by(func.max(similarity).desc(), KgAlias.node_id)
                    .limit(NODES_PER_NAME)
                )
            )
        found += [node_id for node_id in exact if node_id not in found]
    return found


def search_nodes(session: Session, query: str, limit: int) -> list[KgNode]:
    """Nodes whose aliases match the query: exact first, then by prefix or trigram likeness."""
    query = query.strip()
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    score = func.max(
        case(
            (func.lower(KgAlias.alias) == query.lower(), 2.0),
            (KgAlias.alias.ilike(f"{escaped}%"), 1.0 + func.similarity(KgAlias.alias, query)),
            else_=func.similarity(KgAlias.alias, query),
        )
    )
    ranked = (
        select(KgAlias.node_id, score.label("score"))
        .where(or_(KgAlias.alias.op("%")(query), KgAlias.alias.ilike(f"{escaped}%")))
        .group_by(KgAlias.node_id)
        .order_by(score.desc(), KgAlias.node_id)
        .limit(limit)
        .subquery()
    )
    return list(
        session.scalars(
            select(KgNode)
            .join(ranked, ranked.c.node_id == KgNode.id)
            .order_by(ranked.c.score.desc(), KgNode.id)
        )
    )


def _named(
    session: Session, alias_match: ColumnElement[bool], name_match: ColumnElement[bool]
) -> list[int]:
    return list(
        session.scalars(
            select(KgAlias.node_id)
            .where(alias_match)
            .union(select(KgNode.id).where(name_match))
            .limit(NODES_PER_NAME)
        )
    )


WALK: Final = text("""
WITH RECURSIVE walk(node_id, edge_id, chain, depth, ranks, path) AS (
    SELECT id, NULL::bigint, true, 0, ARRAY[array_position(:starts, id)], ARRAY[id]
    FROM kg_node WHERE id = ANY(:starts)
  UNION ALL
    SELECT next.other, next.edge_id, walk.chain AND next.forward, walk.depth + 1,
           walk.ranks || next.rank, walk.path || next.other
    FROM walk
    JOIN kg_node here ON here.id = walk.node_id
    CROSS JOIN LATERAL (
        SELECT edge_id, forward, other, rank
        FROM (
            SELECT e.id AS edge_id,
                   e.src_id = walk.node_id AS forward,
                   CASE WHEN e.src_id = walk.node_id THEN e.dst_id ELSE e.src_id END AS other,
                   row_number() OVER (
                       ORDER BY e.type = ANY(:relations) DESC,
                                e.src_id = walk.node_id DESC,
                                proof.strength DESC NULLS LAST,
                                proof.count DESC,
                                e.id
                   )::int AS rank
            FROM kg_edge e
            CROSS JOIN LATERAL (
                SELECT max(v.strength) AS strength, count(*) AS count
                FROM kg_evidence v WHERE v.edge_id = e.id
            ) proof
            WHERE (e.src_id = walk.node_id OR e.dst_id = walk.node_id)
              AND e.type <> 'PART_OF'
        ) ranked
        WHERE rank <= :fan_out
    ) next
    WHERE walk.depth < :hops AND here.type <> 'Language' AND NOT next.other = ANY(walk.path)
)
SELECT DISTINCT ON (edge_id) edge_id, depth, chain, ranks
FROM walk WHERE edge_id IS NOT NULL
ORDER BY edge_id, NOT chain, depth, ranks
""")


def walk(
    session: Session,
    starts: Sequence[int],
    relations: Sequence[str],
    *,
    hops: int = HOPS,
    fan_out: int = FAN_OUT,
) -> list[Fact]:
    """The edges reached from `starts`, ranked as the module docstring says."""
    if not starts:
        return []
    rows = session.execute(
        WALK,
        {"starts": list(starts), "relations": list(relations), "hops": hops, "fan_out": fan_out},
    ).all()
    found = select(KgEdge.id, KgEdge.type).where(KgEdge.id.in_([row.edge_id for row in rows]))
    types = {edge_id: type_ for edge_id, type_ in session.execute(found)}
    facts = [
        Fact(row.edge_id, row.depth, types[row.edge_id] in relations, row.chain, tuple(row.ranks))
        for row in rows
    ]
    return sorted(facts, key=lambda fact: (not fact.wanted, not fact.chain, fact.depth, fact.ranks))


def graph_context(
    session: Session,
    starts: Sequence[int],
    relations: Sequence[str],
    vector: list[float],
    *,
    site: Site | None = None,
    max_facts: int = MAX_FACTS,
    max_chunks: int = EVIDENCE_CHUNKS,
) -> GraphContext:
    """Walk from `starts`, choose the evidence chunks, and keep the facts they prove."""
    facts = walk(session, starts, relations)[:max_facts]
    proofs = _proofs(session, [fact.edge_id for fact in facts], site, vector)
    definitions = definition_chunks(session, starts, vector, site=site)
    chunk_ids = evidence_chunks(facts, proofs, max_chunks, first=definitions)
    chosen = set(chunk_ids)
    proofs_of_edge: dict[int, list[Proof]] = defaultdict(list)
    for proof in proofs:
        if proof.chunk_id in chosen:
            proofs_of_edge[proof.edge_id].append(proof)
    used = [fact for fact in facts if fact.edge_id in proofs_of_edge]
    return GraphContext(subgraph(session, starts, used, proofs), chunk_ids, dict(proofs_of_edge))


def fact_lines(context: GraphContext, numbers: dict[int, int]) -> list[str]:
    """The facts as text for the prompt, each with the sources that state it and the text
    that does. That text is in the source word for word (graph/checks.py), so the model can
    quote it as it is, even from a table or a drawn tree.

    `numbers` maps a chunk id to its source number.
    """
    names = {node.id: f"{node.name} ({node.type})" for node in context.subgraph.nodes}
    lines = []
    for edge in context.subgraph.edges:
        props = "".join(f", {key}: {value}" for key, value in sorted(edge.props.items()))
        stated = sorted(
            (numbers[proof.chunk_id], collapse(proof.span))
            for proof in context.proofs_of_edge[edge.id]
            if proof.chunk_id in numbers
        )
        where = "; ".join(f'source {number} says "{span}"' for number, span in stated)
        lines.append(f"{names[edge.source]} {edge.type} {names[edge.target]}{props}. {where}")
    return lines


def neighborhood(session: Session, node_id: int, depth: int, fan_out: int) -> Subgraph:
    """The edges around one node, up to `depth` hops, with their evidence (the graph view)."""
    facts = walk(session, [node_id], [], hops=depth, fan_out=fan_out)
    proofs = _proofs(session, [fact.edge_id for fact in facts], None, None)
    proved = {proof.edge_id for proof in proofs}
    return subgraph(session, [node_id], [f for f in facts if f.edge_id in proved], proofs)


def definition_chunks(
    session: Session,
    starts: Sequence[int],
    vector: list[float],
    *,
    site: Site | None = None,
    limit: int = DEFINITIONS,
) -> list[int]:
    """For each start node that is a class or function, in order, the chunk that defines
    it, up to `limit` chunks."""
    named = select(KgNode.id, KgNode.name).where(
        KgNode.id.in_(starts), KgNode.type.in_(DEFINED_TYPES)
    )
    names: dict[int, str] = {node_id: name for node_id, name in session.execute(named)}
    chosen: list[int] = []
    for name in dict.fromkeys(names[start] for start in starts if start in names):
        found = _definition(session, name, vector, site)
        if found is not None and found not in chosen:
            chosen.append(found)
        if len(chosen) == limit:
            break
    return chosen


def _definition(session: Session, name: str, vector: list[float], site: Site | None) -> int | None:
    """The current chunk with a line that opens `name`'s entry: the name at the start of a
    line, maybe after a kind word, then "(" or the line's end. An entry with a kind word
    ("exception RuntimeError") wins over a bare name, which can be a line of example code;
    then the chunk closest to the question."""
    escaped = re.escape(name)
    entry = rf"(^|\n)({ENTRY_KIND})?{escaped}(\(|\n|$)"
    with_kind = rf"(^|\n){ENTRY_KIND}{escaped}(\(|\n|$)"
    query = (
        select(Chunk.id)
        .where(
            Chunk.is_current,
            Chunk.chunker == EXTRACTED_CHUNKER,
            # The full-text index finds the few chunks with the name; the pattern only
            # reads those.
            Chunk.search.op("@@")(func.plainto_tsquery(LANGUAGE, name)),
            Chunk.text.op("~")(entry),
        )
        .order_by(
            case((Chunk.text.op("~")(with_kind), 0), else_=1),
            Chunk.embedding.cosine_distance(vector),
            Chunk.id,
        )
        .limit(1)
    )
    if site is not None:
        query = query.where(Chunk.site == site)
    return session.scalar(query)


def evidence_chunks(
    facts: Sequence[Fact], proofs: Sequence[Proof], limit: int, *, first: Sequence[int] = ()
) -> list[int]:
    """Chunk ids to send: `first`, then the best proof of each fact, taking the hops in turn."""
    best: dict[int, Proof] = {}
    for proof in proofs:
        best.setdefault(proof.edge_id, proof)
    by_depth: dict[int, list[tuple[tuple[bool, bool, float, int], int]]] = defaultdict(list)
    for place, fact in enumerate(facts):
        if fact.edge_id in best:
            proof = best[fact.edge_id]
            far = 2.0 if proof.distance is None else proof.distance  # cosine distance <= 2
            key = (not fact.wanted, not fact.chain, far, place)
            by_depth[fact.depth].append((key, proof.chunk_id))
    queues = [iter([chunk for _, chunk in sorted(by_depth[depth])]) for depth in sorted(by_depth)]
    chosen = list(first)
    while queues and len(chosen) < limit:
        for queue in list(queues):
            # A chunk picked for an earlier fact proves this one too: take the next new one.
            new = next((chunk for chunk in queue if chunk not in chosen), None)
            if new is None:
                queues.remove(queue)
            elif len(chosen) < limit:
                chosen.append(new)
    return chosen


def subgraph(
    session: Session, starts: Sequence[int], facts: Sequence[Fact], proofs: Sequence[Proof]
) -> Subgraph:
    """The facts as edges, in the given order, with their nodes and strongest proofs."""
    by_edge: dict[int, list[Proof]] = defaultdict(list)
    for proof in proofs:
        by_edge[proof.edge_id].append(proof)
    rows = {
        edge.id: edge
        for edge in session.scalars(
            select(KgEdge).where(KgEdge.id.in_([fact.edge_id for fact in facts]))
        )
    }
    edges = []
    for fact in facts:
        edge, found = rows[fact.edge_id], by_edge[fact.edge_id]
        strengths = [p.strength for p in found if p.strength is not None]
        edges.append(
            SubgraphEdge(
                id=edge.id,
                type=edge.type,
                source=edge.src_id,
                target=edge.dst_id,
                props=edge.props,
                confidence=max(strengths) / 10 if strengths else None,
                proofs=[EdgeProof(url=p.url, span=p.span, strength=p.strength) for p in found][
                    :PROOFS_SHOWN
                ],
            )
        )
    node_ids = {*starts, *(e.source for e in edges), *(e.target for e in edges)}
    nodes = [
        SubgraphNode(id=n.id, type=n.type, key=n.key, name=n.name, start=n.id in starts)
        for n in session.scalars(select(KgNode).where(KgNode.id.in_(node_ids)).order_by(KgNode.id))
    ]
    return Subgraph(nodes=nodes, edges=edges)


def chunk_hits(session: Session, chunk_ids: Sequence[int], vector: list[float]) -> list[HybridHit]:
    """The chunks as sources, in the given order, with their distance to the question."""
    distance = Chunk.embedding.cosine_distance(vector).label("distance")
    rows = {
        chunk.id: (chunk, value)
        for chunk, value in session.execute(select(Chunk, distance).where(Chunk.id.in_(chunk_ids)))
    }
    return [
        HybridHit(
            chunk_id=chunk.id,
            document_id=chunk.document_id,
            url=chunk.url,
            site=chunk.site,
            chunker=chunk.chunker,
            heading_path=chunk.heading_path,
            text=chunk.text,
            keyword_rank=None,
            vector_rank=None,
            score=0.0,
            distance=None if value is None else float(value),
        )
        for chunk, value in (rows[chunk_id] for chunk_id in chunk_ids)
    ]


def _proofs(
    session: Session, edge_ids: Sequence[int], site: Site | None, vector: list[float] | None
) -> list[Proof]:
    """Evidence of the edges from current chunks: for each edge the strongest first, then
    the closest to the question."""
    if not edge_ids:
        return []
    distance = (
        cast(null(), Float) if vector is None else Chunk.embedding.cosine_distance(vector)
    ).label("distance")
    query = (
        select(
            KgEvidence.edge_id,
            KgEvidence.chunk_id,
            Chunk.url,
            KgEvidence.span,
            KgEvidence.strength,
            distance,
        )
        .join(Chunk, Chunk.id == KgEvidence.chunk_id)
        .where(KgEvidence.edge_id.in_(edge_ids), Chunk.is_current)
        .order_by(
            KgEvidence.edge_id,
            KgEvidence.strength.desc().nulls_last(),
            distance.asc().nulls_last(),
            KgEvidence.chunk_id,
        )
    )
    if site is not None:
        query = query.where(Chunk.site == site)
    return [
        Proof(edge_id, chunk_id, url, span, strength, None if far is None else float(far))
        for edge_id, chunk_id, url, span, strength, far in session.execute(query)
        if edge_id is not None  # always, by the filter; the column allows NULL for node proofs
    ]
