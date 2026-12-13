"""The extraction answer shape, the prompt, and the item-by-item checks of an answer."""

from typing import Any

import pytest

from docs_crawler.graph.answer import (
    ExtractedEdge,
    ExtractedEdgeType,
    ExtractedNode,
    ExtractedNodeType,
    Extraction,
)
from docs_crawler.graph.checks import check_answer
from docs_crawler.graph.keys import node_ref
from docs_crawler.graph.ontology import EDGE_TYPES
from docs_crawler.graph.prompt import SYSTEM_PROMPT, user_message
from docs_crawler.graph.store import NodeMention
from docs_crawler.llm.qwen import strict_schema

TEXT = (
    "Python docs · json\n\njson.loads(s) deserializes s to a Python object. If the data "
    "being deserialized is not a valid JSON document, a JSONDecodeError will be raised.\n"
    "JSONDecodeError is a subclass of ValueError."
)
KNOWN = [NodeMention(node_ref("Module", "json", "python"), "json", "module: json")]


def node(type_: ExtractedNodeType, name: str, span: str, **fields: Any) -> ExtractedNode:
    values: dict[str, Any] = {"function_kind": None, "web_feature_kind": None}
    values |= {"is_exception": None, **fields}
    return ExtractedNode(type=type_, name=name, description="d", span=span, **values)


End = tuple[ExtractedNodeType, str]


def edge(type_: ExtractedEdgeType, source: End, target: End, **fields: Any) -> ExtractedEdge:
    values: dict[str, Any] = {"strength": 9, "span": "a JSONDecodeError will be raised"}
    values |= {"condition": None, **fields}
    return ExtractedEdge(
        type=type_,
        source=source[1],
        source_type=source[0],
        target=target[1],
        target_type=target[0],
        description="d",
        **values,
    )


LOADS = node("Function", "json.loads", "json.loads(s) deserializes s", function_kind="function")
ERROR = node("Class", "JSONDecodeError", "a JSONDecodeError will be raised", is_exception=True)
RAISES = edge("RAISES", ("Function", "json.loads"), ("Class", "JSONDecodeError"))


def check(nodes: list[ExtractedNode], edges: list[ExtractedEdge]) -> Any:
    return check_answer(Extraction(nodes=nodes, edges=edges), TEXT, "python", KNOWN)


# --- the answer shape and the prompt ---


def test_the_answer_shape_is_accepted_by_strict_mode() -> None:
    schema = strict_schema(Extraction)
    for definition in [schema, *schema["$defs"].values()]:
        assert definition["additionalProperties"] is False
        assert set(definition["required"]) == set(definition["properties"])


def test_the_prompt_lists_every_edge_but_part_of() -> None:
    for edge_type in EDGE_TYPES:
        assert (f"- {edge_type}:" in SYSTEM_PROMPT) == (edge_type != "PART_OF")
    assert "strength: from 1 to 10" in SYSTEM_PROMPT


def test_the_user_message_carries_the_known_facts_and_the_text() -> None:
    message = user_message(TEXT, KNOWN)
    assert message.startswith("Known facts about this page: Module json\n")
    assert message.endswith(TEXT)
    assert user_message("x", []).startswith("Known facts about this page: none")


# --- the checks ---


def test_a_correct_answer_is_kept_whole() -> None:
    checked = check([LOADS, ERROR], [RAISES.model_copy(update={"condition": "invalid JSON"})])

    assert checked.rejections == []
    assert [(m.node.key, m.node.props) for m in checked.nodes] == [
        ("python:json.loads", {"kind": "function"}),
        ("python:JSONDecodeError", {"is_exception": "true"}),
    ]
    [fact] = checked.edges
    assert (fact.type, fact.source.key, fact.target.key) == (
        "RAISES",
        "python:json.loads",
        "python:JSONDecodeError",
    )
    assert (fact.props, fact.strength, fact.description) == ({"condition": "invalid JSON"}, 9, "d")


def test_an_edge_may_end_at_a_known_fact_of_the_page() -> None:
    defined_in = edge("DEFINED_IN", ("Function", "json.loads"), ("Module", "json"), span="json")
    checked = check([LOADS], [defined_in])
    assert checked.rejections == []
    assert checked.edges[0].target.key == "python:json"


def test_a_span_across_a_line_break_still_matches() -> None:
    checked = check([node("Class", "ValueError", "valid JSON\n   document")], [])
    assert checked.rejections == []


@pytest.mark.parametrize(
    ("nodes", "edges", "reason"),
    [
        ([node("Function", "json.dumps", "json.dumps(obj)")], [], "not in the chunk text"),
        ([node("Module", "export hook", "json")], [], "not a code name"),
        ([LOADS, ERROR], [RAISES.model_copy(update={"strength": 11})], "between 1 and 10"),
        ([LOADS, ERROR], [RAISES.model_copy(update={"strength": 0})], "between 1 and 10"),
        ([LOADS, ERROR], [RAISES.model_copy(update={"span": "made up"})], "not in the chunk"),
        (
            [LOADS],
            [edge("RAISES", ("Function", "json.loads"), ("Module", "json"))],
            "may not go from Function to Module",
        ),
        (
            [LOADS],
            [edge("RAISES", ("Function", "json.loads"), ("Class", "TypeError"))],
            "is not a node or a name in the chunk text",
        ),
        ([node("Module", "Python", "json")], [], "is a language"),
        (
            [],
            [edge("USES_CONCEPT", ("Module", "Python"), ("Concept", "JSON document"))],
            "is a language",
        ),
        (
            [ERROR],
            [edge("INHERITS_FROM", ("Class", "JSONDecodeError"), ("Class", "JSONDecodeError"))],
            "to itself",
        ),
    ],
)
def test_bad_items_are_rejected_with_the_reason(
    nodes: list[ExtractedNode], edges: list[ExtractedEdge], reason: str
) -> None:
    checked = check(nodes, edges)
    [rejection] = checked.rejections
    assert reason in rejection.reason
    assert rejection.item["span"]  # the item as the LLM gave it, for the log


def test_one_bad_edge_does_not_drop_the_good_facts() -> None:
    bad = RAISES.model_copy(update={"strength": 42})
    checked = check([LOADS, ERROR], [RAISES, bad])
    assert (len(checked.nodes), len(checked.edges), len(checked.rejections)) == (2, 1, 1)


def test_replaced_by_must_stay_in_one_language() -> None:
    text = "Use the Retry-After header instead of the <meta> element."
    nodes = [
        node("WebFeature", "<meta>", "<meta> element", web_feature_kind="html_element"),
        node("WebFeature", "Retry-After", "Retry-After header", web_feature_kind="http_header"),
    ]
    replaced = edge(
        "REPLACED_BY", ("WebFeature", "<meta>"), ("WebFeature", "Retry-After"), span=text
    )
    checked = check_answer(Extraction(nodes=nodes, edges=[replaced]), text, "html")
    [rejection] = checked.rejections
    assert "crosses languages" in rejection.reason


def test_only_raises_keeps_a_condition() -> None:
    added = node("Version", "3.12", "json")
    added_in = edge("ADDED_IN", ("Function", "json.loads"), ("Version", "3.12"), span="json")
    checked = check([LOADS, added], [added_in.model_copy(update={"condition": "x"})])
    assert checked.edges[0].props == {}


def test_an_edge_end_left_out_of_the_nodes_is_kept_if_the_text_names_it() -> None:
    raises = edge("RAISES", ("Function", "json.loads"), ("Class", "JSONDecodeError"))
    checked = check([], [raises])  # neither end listed: both are written in the text
    assert checked.rejections == []
    assert (checked.edges[0].source.key, checked.edges[0].target.key) == (
        "python:json.loads",
        "python:JSONDecodeError",
    )


def test_an_edge_end_is_kept_if_the_text_names_it_without_its_module() -> None:
    text = "Path.stat() returns information about this path."
    nodes = [node("Function", "Path.stat()", "Path.stat() returns", function_kind="method")]
    method_of = edge("METHOD_OF", ("Function", "Path.stat()"), ("Class", "pathlib.Path"), span=text)
    checked = check_answer(Extraction(nodes=nodes, edges=[method_of]), text, "python")
    assert checked.rejections == []
    assert checked.edges[0].target.key == "python:pathlib.Path"
