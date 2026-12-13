"""Entity resolution: the merge rules of graph/ontology.md.

Rule 1 (same type and key) needs no step of its own: mentions with the same key are one
node as soon as facts are written. `log_rule_one` records the names it joined (the aliases
that differ from the node's name) in the merge log.

Rule 2 (a short name on its module's page): the LLM often writes `loads` on the `json`
page, which becomes a node of its own, `python:loads`, cut off from `json.loads`. The
chunk's modules are its page's `module` site field; a page without one (`asyncio-task.html`,
the howtos, DevDocs) uses the modules the chunk itself names (`asyncio.create_task` names
`asyncio`). When exactly one node of the same type in those modules ends with the short
name, the mention is moved there: the chunk's evidence for the short node, and the chunk's edges to
or from it, now point to the full-name node, and the short name becomes one of its aliases.
A move is per chunk, not per node: `open` on the `os` page is `os.open`, while elsewhere
it can be the built-in. Names of Python built-ins (`open`, `len`, `ValueError`) are never
moved: they are real top-level names. A short node left without evidence is deleted.

Running it again moves nothing new; every move is written to the merge log (`kg_merge`).
Run it while no extraction job is writing (the moves of one run are one transaction).
"""

import builtins
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from sqlalchemy import delete, exists, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased

from docs_crawler.db.models import Document, KgAlias, KgEdge, KgEvidence, KgMerge, KgNode
from docs_crawler.graph.store import upsert_edge

BUILTIN_NAMES: Final = frozenset(dir(builtins))
CODE_TYPES: Final = ("Function", "Class")
PYTHON_KEYS: Final = "python:%"


@dataclass(frozen=True)
class Move:
    """One chunk's mention of a short-name node, moved to the node with the full name."""

    chunk_id: int
    short_id: int
    short_key: str
    alias: str  # the short name, as the chunk wrote it
    full_id: int


@dataclass(frozen=True)
class Resolution:
    moved: int  # chunk mentions moved to a full-name node
    ambiguous: int  # mentions with more than one full name in the module: left alone
    edges_moved: int  # edge evidence moved with them
    nodes_deleted: int  # short nodes left without evidence


def resolve_short_names(session: Session, chunk_ids: Sequence[int] | None = None) -> Resolution:
    """Apply merge rule 2 to the given chunks (all chunks if None)."""
    moves, ambiguous = plan_moves(session, chunk_ids)
    for move in moves:
        _move_node_evidence(session, move)
    edges_moved, old_edges = _move_edge_evidence(session, moves)
    _delete_edges_without_evidence(session, old_edges)
    nodes_deleted = _delete_nodes_without_evidence(session, {move.short_id for move in moves})
    return Resolution(len(moves), ambiguous, edges_moved, nodes_deleted)


def plan_moves(session: Session, chunk_ids: Sequence[int] | None) -> tuple[list[Move], int]:
    """The mentions rule 2 moves, and how many it leaves because the name is ambiguous."""
    full_names = _full_names(session)
    mentions = [row for row in _short_mentions(session, chunk_ids) if row[4] not in BUILTIN_NAMES]
    named = _modules_named(session, {row[0] for row in mentions if row[5] is None})
    moves: list[Move] = []
    ambiguous = 0
    for chunk_id, short_id, type_, key, name, page_module in mentions:
        modules = {page_module} if page_module else named[chunk_id]
        targets = [
            node_id
            for full_name, node_id in full_names[(type_, name)]
            if any(full_name.startswith(f"{module}.") for module in modules)
        ]
        if len(targets) == 1:
            moves.append(Move(chunk_id, short_id, key, name, targets[0]))
        elif targets:
            ambiguous += 1
    return moves, ambiguous


def log_rule_one(session: Session) -> int:
    """Log every name rule 1 joined to a node (an alias other than the node's name)."""
    node = aliased(KgNode)
    moved_by_rule_two = exists().where(
        KgMerge.rule == 2, KgMerge.into_node_id == KgAlias.node_id, KgMerge.alias == KgAlias.alias
    )
    names = (
        select(1, KgAlias.alias, KgAlias.node_id)
        .join(node, node.id == KgAlias.node_id)
        .where(KgAlias.alias != node.name, ~moved_by_rule_two)
    )
    logged = session.scalars(
        insert(KgMerge)
        .from_select(["rule", "alias", "into_node_id"], names)
        .on_conflict_do_nothing()
        .returning(KgMerge.id)
    )
    return len(logged.all())


def _short_mentions(
    session: Session, chunk_ids: Sequence[int] | None
) -> list[tuple[int, int, str, str, str, str | None]]:
    """(chunk, node, type, key, name, page module or None) of short Python names."""
    module = Document.site_fields["module"].astext
    query = (
        select(KgEvidence.chunk_id, KgNode.id, KgNode.type, KgNode.key, KgNode.name, module)
        .join(KgNode, KgNode.id == KgEvidence.node_id)
        .join(Document, Document.id == KgEvidence.document_id)
        .where(
            KgNode.type.in_(CODE_TYPES),
            KgNode.key.like(PYTHON_KEYS),
            ~KgNode.name.contains("."),
        )
        .order_by(KgEvidence.chunk_id, KgNode.id)
    )
    if chunk_ids is not None:
        query = query.where(KgEvidence.chunk_id.in_(chunk_ids))
    return [
        (chunk_id, node_id, type_, key, name, page_module)
        for chunk_id, node_id, type_, key, name, page_module in session.execute(query)
    ]


def _modules_named(session: Session, chunk_ids: set[int]) -> dict[int, set[str]]:
    """The Python modules each chunk names: its Module nodes, and the first part of its
    dotted names (`asyncio.create_task` -> `asyncio`)."""
    modules: dict[int, set[str]] = defaultdict(set)
    if not chunk_ids:
        return modules
    rows = session.execute(
        select(KgEvidence.chunk_id, KgNode.type, KgNode.name)
        .join(KgNode, KgNode.id == KgEvidence.node_id)
        .where(
            KgEvidence.chunk_id.in_(chunk_ids),
            KgNode.key.like(PYTHON_KEYS),
            KgNode.type.in_(("Module", *CODE_TYPES)),
        )
    )
    for chunk_id, type_, name in rows:
        if type_ == "Module":
            modules[chunk_id].add(name)
        elif "." in name:
            modules[chunk_id].add(name.split(".", 1)[0])
    return modules


def _full_names(session: Session) -> dict[tuple[str, str], list[tuple[str, int]]]:
    """Dotted Python names by (type, last part): ("Function", "loads") -> json.loads, ..."""
    rows = session.execute(
        select(KgNode.type, KgNode.name, KgNode.id).where(
            KgNode.type.in_(CODE_TYPES), KgNode.key.like(PYTHON_KEYS), KgNode.name.contains(".")
        )
    )
    names: dict[tuple[str, str], list[tuple[str, int]]] = defaultdict(list)
    for type_, name, node_id in rows:
        names[(type_, name.rsplit(".", 1)[1])].append((name, node_id))
    return names


def _move_node_evidence(session: Session, move: Move) -> None:
    if _has_node_evidence(session, move.chunk_id, move.full_id):
        session.execute(
            delete(KgEvidence).where(
                KgEvidence.chunk_id == move.chunk_id, KgEvidence.node_id == move.short_id
            )
        )
    else:
        session.execute(
            update(KgEvidence)
            .where(KgEvidence.chunk_id == move.chunk_id, KgEvidence.node_id == move.short_id)
            .values(node_id=move.full_id)
        )
    session.execute(
        insert(KgAlias).values(node_id=move.full_id, alias=move.alias).on_conflict_do_nothing()
    )
    session.execute(
        insert(KgMerge)
        .values(
            rule=2,
            alias=move.alias,
            from_key=move.short_key,
            into_node_id=move.full_id,
            chunk_id=move.chunk_id,
        )
        .on_conflict_do_nothing()
    )


def _move_edge_evidence(session: Session, moves: Sequence[Move]) -> tuple[int, set[int]]:
    """Point each moved chunk's edges at the full-name nodes; return (moved, old edge ids)."""
    renamed: dict[int, dict[int, int]] = defaultdict(dict)  # chunk -> short id -> full id
    for move in moves:
        renamed[move.chunk_id][move.short_id] = move.full_id
    if not renamed:
        return 0, set()
    short_ids = {move.short_id for move in moves}
    rows = session.execute(
        select(
            KgEvidence.id,
            KgEvidence.chunk_id,
            KgEdge.id,
            KgEdge.type,
            KgEdge.src_id,
            KgEdge.dst_id,
            KgEdge.props,
        )
        .join(KgEdge, KgEdge.id == KgEvidence.edge_id)
        .where(
            KgEvidence.chunk_id.in_(renamed),
            KgEdge.src_id.in_(short_ids) | KgEdge.dst_id.in_(short_ids),
        )
        .order_by(KgEvidence.id)
    ).all()
    moved = 0
    old_edges: set[int] = set()
    for evidence_id, chunk_id, edge_id, edge_type, src_id, dst_id, props in rows:
        names = renamed[chunk_id]
        src, dst = names.get(src_id, src_id), names.get(dst_id, dst_id)
        if (src, dst) == (src_id, dst_id):
            continue  # another chunk's short name; this chunk's mention was not moved
        old_edges.add(edge_id)
        new_edge = None if src == dst else upsert_edge(session, edge_type, src, dst, props)
        if new_edge is None or _has_edge_evidence(session, chunk_id, new_edge):
            # An edge to itself is not allowed, and the chunk may already prove the new one.
            session.execute(delete(KgEvidence).where(KgEvidence.id == evidence_id))
        else:
            session.execute(
                update(KgEvidence).where(KgEvidence.id == evidence_id).values(edge_id=new_edge)
            )
            moved += 1
    return moved, old_edges


def _has_node_evidence(session: Session, chunk_id: int, node_id: int) -> bool:
    found = exists().where(KgEvidence.chunk_id == chunk_id, KgEvidence.node_id == node_id)
    return bool(session.scalar(select(found)))


def _has_edge_evidence(session: Session, chunk_id: int, edge_id: int) -> bool:
    found = exists().where(KgEvidence.chunk_id == chunk_id, KgEvidence.edge_id == edge_id)
    return bool(session.scalar(select(found)))


def _delete_edges_without_evidence(session: Session, edge_ids: set[int]) -> None:
    if edge_ids:
        session.execute(
            delete(KgEdge).where(
                KgEdge.id.in_(edge_ids), ~exists().where(KgEvidence.edge_id == KgEdge.id)
            )
        )


def _delete_nodes_without_evidence(session: Session, node_ids: set[int]) -> int:
    """Delete the short nodes no chunk mentions any more (their aliases go with them)."""
    if not node_ids:
        return 0
    unused = (
        KgNode.id.in_(node_ids),
        ~exists().where(KgEvidence.node_id == KgNode.id),
        ~exists().where((KgEdge.src_id == KgNode.id) | (KgEdge.dst_id == KgNode.id)),
    )
    count = session.scalar(select(func.count()).where(*unused)) or 0
    session.execute(delete(KgNode).where(*unused))
    return count
