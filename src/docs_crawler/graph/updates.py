"""Graph updates: a page's new version replaces the facts of its old versions.

When the index job makes a new version current (rag/indexing.py), in the transaction that
retires the old chunks:

1. the evidence of the page's older versions is deleted;
2. edges left without evidence are deleted, then nodes left without evidence or edges.

The index job then queues the new version's section chunks for extraction, which writes
what the page says now. A fact the new version still states comes back (an unchanged chunk
text is answered from the extraction cache, without a model call); a fact no page states
any more is gone.
"""

from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from docs_crawler.db.models import Chunk, KgEvidence
from docs_crawler.graph.store import delete_unsupported_edges, delete_unsupported_nodes


@dataclass(frozen=True)
class DroppedFacts:
    evidence: int
    edges: int
    nodes: int


def drop_old_version_facts(session: Session, page_id: int, version: int) -> DroppedFacts:
    """Remove what versions older than `version` of the page said, and what only they said."""
    old_chunks = select(Chunk.id).where(Chunk.page_id == page_id, Chunk.version < version)
    dropped = session.execute(
        delete(KgEvidence)
        .where(KgEvidence.chunk_id.in_(old_chunks))
        .returning(KgEvidence.node_id, KgEvidence.edge_id)
    ).all()
    edges = delete_unsupported_edges(session, {e for _, e in dropped if e is not None})
    nodes = delete_unsupported_nodes(session, {n for n, _ in dropped if n is not None})
    return DroppedFacts(evidence=len(dropped), edges=edges, nodes=nodes)
