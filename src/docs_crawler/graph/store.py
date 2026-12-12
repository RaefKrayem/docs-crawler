"""Write facts found in one chunk into the graph, each with its evidence.

Every write is idempotent: a node is one row per (type, key), an edge one row per
(type, source, target, props), and a chunk gives at most one piece of evidence per node or
edge. Extracting a chunk again first deletes that chunk's evidence, then writes it anew.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import delete, select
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


@dataclass
class _ChunkWriter:
    session: Session
    chunk: Chunk
    node_ids: dict[tuple[str, str], int] = field(default_factory=dict)

    def node(self, mention: NodeMention) -> int:
        ref = mention.node
        node_id = self.node_ids.get((ref.type, ref.key))
        if node_id is None:
            node_id = _upsert_node(self.session, ref)
            self.node_ids[(ref.type, ref.key)] = node_id
            self.evidence(node_id=node_id, span=mention.span, description=mention.description)
            for edge_type, target in structural_edges(ref):
                self.edge(EdgeMention(edge_type, ref, target, mention.span))
        for alias in {ref.name, mention.alias.strip()} - {""}:
            self.session.execute(
                insert(KgAlias).values(node_id=node_id, alias=alias).on_conflict_do_nothing()
            )
        return node_id

    def edge(self, mention: EdgeMention) -> None:
        source, target = mention.source, mention.target
        if not edge_allowed(mention.type, source.type, target.type):
            raise EdgeRuleError(f"{mention.type} may not go from {source.type} to {target.type}")
        if (source.type, source.key) == (target.type, target.key):
            raise EdgeRuleError(f"{mention.type} from {source.key} to itself")
        src_id = self.node(NodeMention(source, source.name, mention.span))
        dst_id = self.node(NodeMention(target, target.name, mention.span))
        edge_id = _upsert_edge(self.session, mention.type, src_id, dst_id, mention.props)
        self.evidence(
            edge_id=edge_id,
            span=mention.span,
            description=mention.description,
            strength=mention.strength,
        )

    def evidence(
        self,
        *,
        span: str,
        description: str | None,
        node_id: int | None = None,
        edge_id: int | None = None,
        strength: int | None = None,
    ) -> None:
        self.session.execute(
            insert(KgEvidence)
            .values(
                node_id=node_id,
                edge_id=edge_id,
                document_id=self.chunk.document_id,
                document_version=self.chunk.version,
                chunk_id=self.chunk.id,
                source_url=self.chunk.url,
                span=span,
                description=description,
                strength=strength,
            )
            .on_conflict_do_nothing()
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
    module). Raises EdgeRuleError for an edge the ontology does not allow; check edges
    before calling, since nothing of a failed call should be kept.
    """
    writer = _ChunkWriter(session, chunk)
    for node in nodes:
        writer.node(node)
    for edge in edges:
        writer.edge(edge)


def delete_chunk_evidence(session: Session, chunk_id: int) -> None:
    """Remove what one chunk said, before it is extracted again."""
    session.execute(delete(KgEvidence).where(KgEvidence.chunk_id == chunk_id))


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


def _upsert_edge(
    session: Session, edge_type: EdgeType, src_id: int, dst_id: int, props: dict[str, str]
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
