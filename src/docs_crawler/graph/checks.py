"""Check an extraction answer item by item against the ontology and the chunk text.

A bad node or edge is rejected with its reason (stored and logged by the job); the rest of
the answer is kept, so one wrong edge does not throw away the good facts beside it.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field

from docs_crawler.graph.answer import (
    ExtractedEdge,
    ExtractedNode,
    ExtractedNodeType,
    Extraction,
)
from docs_crawler.graph.keys import InvalidNameError, NodeRef, node_ref
from docs_crawler.graph.ontology import Language, edge_allowed
from docs_crawler.graph.store import EdgeMention, NodeMention

MIN_STRENGTH, MAX_STRENGTH = 1, 10
# Language names the LLM sometimes gives as a Module or Class. The Language nodes are made
# by code; `html` and `http` are left out, since they are also Python modules.
LANGUAGE_NOT_CODE = frozenset({"python", "javascript"})


class RuleError(ValueError):
    """An item that breaks an ontology rule or is not backed by the chunk text."""


@dataclass(frozen=True)
class Rejection:
    reason: str
    item: dict[str, object]  # the node or edge as the LLM gave it


@dataclass
class CheckedFacts:
    nodes: list[NodeMention] = field(default_factory=list)
    edges: list[EdgeMention] = field(default_factory=list)
    rejections: list[Rejection] = field(default_factory=list)


def check_answer(
    answer: Extraction,
    chunk_text: str,
    language: Language | None,
    known: Sequence[NodeMention] = (),
) -> CheckedFacts:
    """Split the answer into facts to store and items to reject, with the reason."""
    text = collapse(chunk_text)
    checked = CheckedFacts()
    by_name: dict[tuple[str, str], NodeRef] = {(m.node.type, m.node.name): m.node for m in known}
    keys: set[tuple[str, str]] = {(m.node.type, m.node.key) for m in known}
    for node in answer.nodes:
        try:
            ref = _checked_node(node, text, language)
        except (InvalidNameError, RuleError) as error:
            checked.rejections.append(Rejection(str(error), node.model_dump()))
            continue
        checked.nodes.append(NodeMention(ref, node.name, node.span, node.description))
        by_name[(node.type, node.name)] = ref
        keys.add((ref.type, ref.key))
    for edge in answer.edges:
        try:
            checked.edges.append(_checked_edge(edge, text, language, by_name, keys))
        except (InvalidNameError, RuleError) as error:
            checked.rejections.append(Rejection(str(error), edge.model_dump()))
    return checked


def collapse(text: str) -> str:
    """Whitespace collapsed, so a span copied across a line break still matches."""
    return " ".join(text.split())


def _checked_node(node: ExtractedNode, text: str, language: Language | None) -> NodeRef:
    _require_span(node.span, text)
    _require_not_language(node.name)
    props: dict[str, str] = {}
    if node.type == "Function" and node.function_kind:
        props["kind"] = node.function_kind
    elif node.type == "Class" and node.is_exception is not None:
        props["is_exception"] = str(node.is_exception).lower()
    elif node.type == "WebFeature" and node.web_feature_kind:
        props["kind"] = node.web_feature_kind
    return node_ref(node.type, node.name, language, props)


def _checked_edge(
    edge: ExtractedEdge,
    text: str,
    language: Language | None,
    by_name: dict[tuple[str, str], NodeRef],
    keys: set[tuple[str, str]],
) -> EdgeMention:
    if not edge_allowed(edge.type, edge.source_type, edge.target_type):
        raise RuleError(f"{edge.type} may not go from {edge.source_type} to {edge.target_type}")
    if not MIN_STRENGTH <= edge.strength <= MAX_STRENGTH:
        raise RuleError(f"strength {edge.strength} is not between 1 and 10")
    _require_span(edge.span, text)
    source = _end(edge.source, edge.source_type, text, language, by_name, keys)
    target = _end(edge.target, edge.target_type, text, language, by_name, keys)
    if source.key == target.key:
        raise RuleError(f"{edge.type} from {source.key} to itself")
    if edge.type == "REPLACED_BY" and _language_of(source) != _language_of(target):
        raise RuleError(f"REPLACED_BY crosses languages: {source.key} -> {target.key}")
    props = {"condition": edge.condition} if edge.type == "RAISES" and edge.condition else {}
    return EdgeMention(
        edge.type,
        source,
        target,
        edge.span,
        props=props,
        description=edge.description,
        strength=edge.strength,
    )


def _end(
    name: str,
    node_type: ExtractedNodeType,
    text: str,
    language: Language | None,
    by_name: dict[tuple[str, str], NodeRef],
    keys: set[tuple[str, str]],
) -> NodeRef:
    """The node an edge end names: one of the answer's nodes, a known fact of the page, or
    a name the LLM forgot to list as a node, if the chunk text contains it."""
    found = by_name.get((node_type, name))
    if found is not None:
        return found
    if node_type == "WebFeature":  # its key needs the kind, which only a node gives
        raise RuleError(f"edge end WebFeature {name!r} is not a node of this chunk")
    _require_not_language(name)
    ref = node_ref(node_type, name, language)
    if (ref.type, ref.key) in keys or _named_in(name, text):
        return ref
    raise RuleError(f"edge end {node_type} {name!r} is not a node or a name in the chunk text")


def _language_of(ref: NodeRef) -> str:
    prefix = ref.key.partition(":")[0]
    return prefix.partition("_")[0]  # html_element -> html, http_header -> http


def _named_in(name: str, text: str) -> bool:
    """The text names it, maybe without the module: "Path" for pathlib.Path."""
    folded = text.casefold()
    return any(
        part in folded for part in {collapse(name).casefold(), name.rsplit(".", 1)[-1].casefold()}
    )


def _require_not_language(name: str) -> None:
    if name.strip().casefold() in LANGUAGE_NOT_CODE:
        raise RuleError(f"{name!r} is a language, which only code adds to the graph")


def _require_span(span: str, text: str) -> None:
    if not span.strip() or collapse(span) not in text:
        raise RuleError(f"span {span[:80]!r} is not in the chunk text")
