"""Identity keys, structural edges and site-field facts of the knowledge graph."""

from collections.abc import Sequence
from pathlib import Path

import pytest

from docs_crawler.graph.keys import (
    InvalidNameError,
    NodeRef,
    node_ref,
    page_language,
    structural_edges,
)
from docs_crawler.graph.ontology import Language, NodeType, edge_allowed
from docs_crawler.graph.site_facts import site_fact_mentions
from docs_crawler.processing.clean import Site
from docs_crawler.processing.extractors import extract_site_fields

FIXTURES = Path(__file__).parent.parent / "fixtures" / "html"


@pytest.mark.parametrize(
    ("node_type", "name", "language", "key", "shown_as"),
    [
        ("Function", "json.loads()", "python", "python:json.loads", "json.loads"),
        ("Function", "`json.loads(s, *, cls=None)`", "python", "python:json.loads", "json.loads"),
        ("Class", "builtins.ValueError", "python", "python:ValueError", "ValueError"),
        ("Module", "os.path", "python", "python:os.path", "os.path"),
        ("Function", "Array.prototype.map", "javascript", "javascript:Array.prototype.map", None),
        ("Class", "Promise", "javascript", "javascript:Promise", "Promise"),
        ("Version", "Python 3.12.1", "python", "python:3.12", "3.12"),
        ("Version", "version 3.12", "python", "python:3.12", "3.12"),
        ("Version", "ES6", "javascript", "javascript:ES2015", "ES2015"),
        ("Version", "ECMAScript 2020", "javascript", "javascript:ES2020", "ES2020"),
        ("Version", "ES5", "javascript", "javascript:ES5", "ES5"),
        ("Concept", "Event  Loops", None, "concept:event loop", "event loop"),
        ("Concept", "Properties", None, "concept:property", "property"),
        ("Concept", "class", None, "concept:class", "class"),
        ("Language", "JavaScript", None, "javascript", "JavaScript"),
    ],
)
def test_names_become_keys(
    node_type: NodeType, name: str, language: Language | None, key: str, shown_as: str | None
) -> None:
    ref = node_ref(node_type, name, language)
    assert ref.key == key
    assert ref.name == (shown_as or name)


@pytest.mark.parametrize(
    ("kind", "name", "key"),
    [
        ("html_element", "<Dialog>", "html_element:dialog"),
        ("http_header", "Retry-After", "http_header:retry-after"),
        ("http_status", "429", "http_status:429"),
        ("http_status", "429 Too Many Requests", "http_status:429 too many requests"),
    ],
)
def test_web_features_are_keyed_by_kind(kind: str, name: str, key: str) -> None:
    assert node_ref("WebFeature", name, "html", {"kind": kind}).key == key


def test_case_is_kept_in_code_names() -> None:
    promise = node_ref("Class", "Promise", "javascript")
    lowercase = node_ref("Class", "promise", "javascript")
    assert promise.key != lowercase.key


@pytest.mark.parametrize(
    ("node_type", "name", "language", "props"),
    [
        ("Module", "export hook", "python", {}),  # not a dotted name
        ("Module", "Array", "javascript", {}),  # modules are Python only
        ("Function", "json.loads", None, {}),  # no language for the page
        ("Version", "the latest release", "python", {}),
        ("Version", "5", "html", {}),  # HTML has no versions in the ontology
        ("WebFeature", "dialog", "html", {"kind": "css_property"}),
        ("WebFeature", "JSON double-quoted strings", "html", {"kind": "html_attribute"}),
        ("WebFeature", "RFC 7159", "http", {"kind": "http_status"}),
        ("Language", "Rust", None, {}),
        ("Concept", "  ", None, {}),
    ],
)
def test_names_without_a_key_are_refused(
    node_type: NodeType, name: str, language: Language | None, props: dict[str, str]
) -> None:
    with pytest.raises(InvalidNameError):
        node_ref(node_type, name, language, props)


def keys(edges: Sequence[tuple[str, NodeRef]]) -> list[tuple[str, str]]:
    return [(edge_type, target.key) for edge_type, target in edges]


def test_structural_edges_follow_from_the_key() -> None:
    assert keys(structural_edges(node_ref("Module", "json", "python"))) == [("PART_OF", "python")]
    assert keys(structural_edges(node_ref("Module", "os.path", "python"))) == [
        ("DEFINED_IN", "python:os")
    ]
    assert keys(structural_edges(node_ref("Version", "3.12", "python"))) == [("PART_OF", "python")]
    assert keys(structural_edges(node_ref("Class", "Promise", "javascript"))) == [
        ("PART_OF", "javascript")
    ]
    header = node_ref("WebFeature", "Retry-After", "http", {"kind": "http_header"})
    assert keys(structural_edges(header)) == [("PART_OF", "http")]
    # Code inside a module reaches its language through DEFINED_IN, which the LLM finds.
    assert structural_edges(node_ref("Function", "json.loads", "python")) == []
    assert structural_edges(node_ref("Class", "Array.Iterator", "javascript")) == []
    assert structural_edges(node_ref("Concept", "concurrency", None)) == []


def test_edge_endpoints_follow_the_ontology() -> None:
    assert edge_allowed("RAISES", "Function", "Class")
    assert not edge_allowed("RAISES", "Function", "Module")
    assert edge_allowed("PART_OF", "Version", "Language")
    assert not edge_allowed("PART_OF", "Function", "Language")


@pytest.mark.parametrize(
    ("site", "fields", "language"),
    [
        ("python_docs", {}, "python"),
        ("devdocs", {"doc_slug": "python"}, "python"),
        ("devdocs", {"doc_slug": "javascript"}, "javascript"),
        ("mdn", {"section": "Web/JavaScript/Reference"}, "javascript"),
        ("mdn", {"section": "Web/HTML/Guides"}, "html"),
        ("mdn", {"section": "Web/HTTP"}, "http"),
        ("mdn", {"section": "Web/CSS"}, None),
        ("testsite", {}, "python"),
    ],
)
def test_page_language_comes_from_site_fields(
    site: Site, fields: dict[str, str], language: Language | None
) -> None:
    assert page_language(site, fields) == language


def test_site_fields_of_the_json_page_give_module_version_and_language() -> None:
    html = (FIXTURES / "python_docs" / "json.html").read_text(encoding="utf-8")
    fields = extract_site_fields("python_docs", html, "https://docs.python.org/3/library/json.html")

    mentions = site_fact_mentions("python_docs", fields)

    assert {(m.node.type, m.node.key) for m in mentions} == {
        ("Language", "python"),
        ("Module", "python:json"),
        ("Version", "python:3.15"),
    }
    assert all(m.span for m in mentions)


def test_a_bad_site_field_value_is_skipped() -> None:
    mentions = site_fact_mentions("python_docs", {"module": "export-hook", "docs_version": "3.15"})
    assert {m.node.type for m in mentions} == {"Language", "Version"}


def test_mdn_and_devdocs_pages_give_their_language() -> None:
    [mdn] = site_fact_mentions("mdn", {"section": "Web/HTTP/Reference"})
    assert (mdn.node.key, mdn.span) == ("http", "section: Web/HTTP/Reference")
    devdocs = site_fact_mentions("devdocs", {"doc_slug": "python", "doc_version": "3.15"})
    assert {m.node.key for m in devdocs} == {"python", "python:3.15"}
