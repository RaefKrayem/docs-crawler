"""The shape the LLM must answer in when it extracts facts from one chunk.

Qwen's strict JSON-schema mode needs every object closed to extra fields and every field
listed, so each property a node or edge type may carry is its own field, null when it
does not apply. Language nodes and PART_OF edges are left out: code makes them from the
site fields and the keys (graph/site_facts.py, graph/keys.py).
"""

from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from docs_crawler.graph.ontology import WebFeatureKind

# Raised whenever the prompt or the answer shape changes: cached answers of an older
# prompt are then not reused.
PROMPT_VERSION: Final = 1

ExtractedNodeType = Literal["Module", "Class", "Function", "WebFeature", "Version", "Concept"]
ExtractedEdgeType = Literal[
    "DEFINED_IN",
    "METHOD_OF",
    "INHERITS_FROM",
    "RAISES",
    "RETURNS",
    "ADDED_IN",
    "DEPRECATED_IN",
    "REPLACED_BY",
    "USES_CONCEPT",
]


class ExtractedNode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: ExtractedNodeType
    name: str  # exactly as written in the text
    description: str  # one sentence, from the text only
    span: str  # copied word for word from the text
    function_kind: Literal["function", "method"] | None  # Function only
    web_feature_kind: WebFeatureKind | None  # WebFeature only
    is_exception: bool | None  # Class only


class ExtractedEdge(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: ExtractedEdgeType
    source: str
    source_type: ExtractedNodeType
    target: str
    target_type: ExtractedNodeType
    description: str  # how the text links the two
    strength: int  # 1-10, checked in code: strict mode may not enforce a range
    span: str
    condition: str | None  # RAISES only: when the error is raised


class Extraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nodes: list[ExtractedNode]
    edges: list[ExtractedEdge]
