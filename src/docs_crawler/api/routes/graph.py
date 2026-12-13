"""The knowledge graph for the graph view: find a node, then see its neighborhood."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import BaseModel

from docs_crawler.api.deps import SessionDep, UserDep
from docs_crawler.db.models import KgNode
from docs_crawler.graph.retrieval import Subgraph, neighborhood, search_nodes

router = APIRouter(prefix="/graph", tags=["graph"])


class NodeOut(BaseModel):
    id: int
    type: str
    key: str
    name: str


@router.get("/nodes", summary="Find nodes by name or alias")
def find_nodes(
    session: SessionDep,
    user: UserDep,
    q: Annotated[str, Query(min_length=1, max_length=200, examples=["json.loads"])],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> list[NodeOut]:
    """Exact alias matches first, then aliases that start with `q`, then similar ones."""
    return [
        NodeOut.model_validate(node, from_attributes=True)
        for node in search_nodes(session, q, limit)
    ]


@router.get(
    "/nodes/{node_id}/neighbors",
    summary="The subgraph around a node",
    description="The edges up to `depth` hops from the node, at most `fan_out` from each node "
    "(the strongest first), each with the pages and text that state it. Walks do not go "
    "through Language nodes.",
)
def neighbors(
    node_id: Annotated[int, Path()],
    session: SessionDep,
    user: UserDep,
    depth: Annotated[int, Query(ge=1, le=2)] = 1,
    fan_out: Annotated[int, Query(ge=1, le=50)] = 25,
) -> Subgraph:
    if session.get(KgNode, node_id) is None:
        raise HTTPException(404, f"there is no node {node_id}")
    return neighborhood(session, node_id, depth, fan_out)
