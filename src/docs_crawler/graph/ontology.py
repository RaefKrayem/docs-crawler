"""The node and edge types of the knowledge graph, as code (rules in graph/ontology.md).

Extraction may only use these types, and an edge only between the endpoint types listed
for it; anything else is rejected.
"""

from typing import Final, Literal, get_args

NodeType = Literal["Language", "Module", "Class", "Function", "WebFeature", "Version", "Concept"]
EdgeType = Literal[
    "DEFINED_IN",
    "METHOD_OF",
    "INHERITS_FROM",
    "RAISES",
    "RETURNS",
    "ADDED_IN",
    "DEPRECATED_IN",
    "REPLACED_BY",
    "USES_CONCEPT",
    "PART_OF",
]
# The languages and web standards the crawled sites document.
Language = Literal["python", "javascript", "html", "http"]
WebFeatureKind = Literal[
    "html_element", "html_attribute", "http_header", "http_method", "http_status"
]

NODE_TYPES: Final = get_args(NodeType)
EDGE_TYPES: Final = get_args(EdgeType)
LANGUAGES: Final = get_args(Language)
WEB_FEATURE_KINDS: Final = get_args(WebFeatureKind)
LANGUAGE_NAMES: Final[dict[Language, str]] = {
    "python": "Python",
    "javascript": "JavaScript",
    "html": "HTML",
    "http": "HTTP",
}

_CODE: Final[frozenset[NodeType]] = frozenset({"Module", "Class", "Function"})
_HAS_VERSIONS: Final[frozenset[NodeType]] = frozenset({"Module", "Class", "Function"})
# Allowed (source types, target types) per edge type: the table in graph/ontology.md.
EDGE_ENDPOINTS: Final[dict[EdgeType, tuple[frozenset[NodeType], frozenset[NodeType]]]] = {
    "DEFINED_IN": (_CODE, frozenset({"Module"})),
    "METHOD_OF": (frozenset({"Function"}), frozenset({"Class"})),
    "INHERITS_FROM": (frozenset({"Class"}), frozenset({"Class"})),
    "RAISES": (frozenset({"Function", "Class"}), frozenset({"Class"})),
    "RETURNS": (frozenset({"Function"}), frozenset({"Class"})),
    "ADDED_IN": (_HAS_VERSIONS, frozenset({"Version"})),
    "DEPRECATED_IN": (_HAS_VERSIONS, frozenset({"Version"})),
    "REPLACED_BY": (_CODE | {"WebFeature"}, _CODE | {"WebFeature"}),
    "USES_CONCEPT": (_CODE | {"WebFeature"}, frozenset({"Concept"})),
    "PART_OF": (
        frozenset({"Module", "Class", "WebFeature", "Version"}),
        frozenset({"Language"}),
    ),
}


def edge_allowed(edge: EdgeType, source: NodeType, target: NodeType) -> bool:
    sources, targets = EDGE_ENDPOINTS[edge]
    return source in sources and target in targets
