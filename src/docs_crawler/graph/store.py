"""Write facts found in one chunk into the graph, each with its evidence.

Every write is idempotent: a node is one row per (type, key), an edge one row per
(type, source, target, props), and a chunk gives at most one piece of evidence per node or
edge. Extracting a chunk again first deletes that chunk's evidence, then writes it anew.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field

from sqlalchemy import delete, exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from docs_crawler.db.models import Chunk, KgAlias, KgEdge, KgEvidence, KgNode
from docs_crawler.graph.keys import NodeRef, structural_edges
from docs_crawler.graph.ontology import EdgeType, edge_allowed


class EdgeRuleError(ValueError):
    """An edge the ontology does not allow (wrong endpoint types, or to itself)."""


@dataclass(frozen=True)
class NodeMention:
    """A node as found in a chunk: the name as written becomes an alias."""

    node: NodeRef
    alias: str
    span: str
    description: str | None = None


@dataclass(frozen=True)
class EdgeMention:
    type: EdgeType
    source: NodeRef
    target: NodeRef
    span: str
    props: dict[str, str] = field(default_factory=dict)
    description: str | None = None
    strength: int | None = None  # 1-10 from the LLM; None for facts made by code


NodeKey = tuple[str, str]  # (type, key)
EdgeKey = tuple[str, NodeKey, NodeKey, tuple[tuple[str, str], ...]]  # props sorted


@dataclass
class _ChunkFacts:
    """Everything one chunk says, gathered before anything is written.

    The rows are then written in one fixed order: nodes, aliases and edges, each sorted
    by key. Two workers that write the same nodes (`python`, `json`) at once then wait for
    each other instead of deadlocking, which they could if each wrote in its own order.
    """

    nodes: dict[NodeKey, NodeMention] = field(default_factory=dict)  # first mention
    aliases: set[tuple[NodeKey, str]] = field(default_factory=set)
    edges: dict[EdgeKey, EdgeMention] = field(default_factory=dict)  # first mention

    def add_node(self, mention: NodeMention) -> None:
        ref = mention.node
        key = (ref.type, ref.key)
        self.aliases.update((key, alias) for alias in {ref.name, mention.alias.strip()} - {""})
        if key in self.nodes:
            return
        self.nodes[key] = mention
        for edge_type, target in structural_edges(ref):
            self.add_edge(EdgeMention(edge_type, ref, target, mention.span))

    def add_edge(self, mention: EdgeMention) -> None:
        source, target = mention.source, mention.target
        if not edge_allowed(mention.type, source.type, target.type):
            raise EdgeRuleError(f"{mention.type} may not go from {source.type} to {target.type}")
        if (source.type, source.key) == (target.type, target.key):
            raise EdgeRuleError(f"{mention.type} from {source.key} to itself")
        self.add_node(NodeMention(source, source.name, mention.span))
        self.add_node(NodeMention(target, target.name, mention.span))
        key = (
            mention.type,
            (source.type, source.key),
            (target.type, target.key),
            tuple(sorted(mention.props.items())),
        )
        self.edges.setdefault(key, mention)

    def write(self, session: Session, chunk: Chunk) -> None:
        node_ids = {key: _upsert_node(session, self.nodes[key].node) for key in sorted(self.nodes)}
        for key, alias in sorted(self.aliases):
            session.execute(
                insert(KgAlias).values(node_id=node_ids[key], alias=alias).on_conflict_do_nothing()
            )
        edge_ids = {
            key: upsert_edge(session, key[0], node_ids[key[1]], node_ids[key[2]], dict(key[3]))
            for key in sorted(self.edges)
        }
        for key, node in self.nodes.items():
            _add_evidence(session, chunk, node.span, node.description, node_id=node_ids[key])
        for edge_key, edge in self.edges.items():
            _add_evidence(
                session,
                chunk,
                edge.span,
                edge.description,
                edge_id=edge_ids[edge_key],
                strength=edge.strength,
            )


def store_facts(
    session: Session,
    chunk: Chunk,
    nodes: Sequence[NodeMention],
    edges: Sequence[EdgeMention],
) -> None:
    """Write the nodes and edges found in `chunk`, with their evidence.

    The ends of an edge are written too, if `nodes` does not list them, and so are the
    edges that follow from a node's key (PART_OF its language, DEFINED_IN its parent
    module). Raises EdgeRuleError, before writing anything, for an edge the ontology does
    not allow.
    """
    facts = _ChunkFacts()
    for node in nodes:
        facts.add_node(node)
    for edge in edges:
        facts.add_edge(edge)
    facts.write(session, chunk)


def delete_chunk_evidence(session: Session, chunk_id: int) -> None:
    """Remove what one chunk said, before it is extracted again."""
    session.execute(delete(KgEvidence).where(KgEvidence.chunk_id == chunk_id))


def delete_unsupported_edges(session: Session, edge_ids: Collection[int]) -> int:
    """Delete the edges among `edge_ids` that no evidence supports any more; return how many."""
    if not edge_ids:
        return 0
    deleted = session.scalars(
        delete(KgEdge)
        .where(KgEdge.id.in_(edge_ids), ~exists().where(KgEvidence.edge_id == KgEdge.id))
        .returning(KgEdge.id)
    )
    return len(deleted.all())


def delete_unsupported_nodes(session: Session, node_ids: Collection[int]) -> int:
    """Delete the nodes among `node_ids` with no evidence and no edge (aliases go with them).

    Delete the unsupported edges first: an edge keeps its two ends.
    """
    if not node_ids:
        return 0
    deleted = session.scalars(
        delete(KgNode)
        .where(
            KgNode.id.in_(node_ids),
            ~exists().where(KgEvidence.node_id == KgNode.id),
            ~exists().where((KgEdge.src_id == KgNode.id) | (KgEdge.dst_id == KgNode.id)),
        )
        .returning(KgNode.id)
    )
    return len(deleted.all())


def _upsert_node(session: Session, ref: NodeRef) -> int:
    inserted = session.execute(
        insert(KgNode)
        .values(type=ref.type, key=ref.key, name=ref.name, props=dict(ref.props))
        .on_conflict_do_nothing(index_elements=[KgNode.type, KgNode.key])
        .returning(KgNode.id)
    ).scalar_one_or_none()
    if inserted is not None:
        return inserted
    # Already there, maybe just written by another worker, whose commit Postgres waited for.
    return session.execute(
        select(KgNode.id).where(KgNode.type == ref.type, KgNode.key == ref.key)
    ).scalar_one()


def upsert_edge(
    session: Session, edge_type: str, src_id: int, dst_id: int, props: dict[str, str]
) -> int:
    inserted = session.execute(
        insert(KgEdge)
        .values(type=edge_type, src_id=src_id, dst_id=dst_id, props=props)
        .on_conflict_do_nothing(
            index_elements=[KgEdge.type, KgEdge.src_id, KgEdge.dst_id, KgEdge.props]
        )
        .returning(KgEdge.id)
    ).scalar_one_or_none()
    if inserted is not None:
        return inserted
    return session.execute(
        select(KgEdge.id).where(
            KgEdge.type == edge_type,
            KgEdge.src_id == src_id,
            KgEdge.dst_id == dst_id,
            KgEdge.props == props,
        )
    ).scalar_one()


def _add_evidence(
    session: Session,
    chunk: Chunk,
    span: str,
    description: str | None,
    *,
    node_id: int | None = None,
    edge_id: int | None = None,
    strength: int | None = None,
) -> None:
    session.execute(
        insert(KgEvidence)
        .values(
            node_id=node_id,
            edge_id=edge_id,
            document_id=chunk.document_id,
            document_version=chunk.version,
            chunk_id=chunk.id,
            source_url=chunk.url,
            span=span,
            description=description,
            strength=strength,
        )
        .on_conflict_do_nothing()
    )
