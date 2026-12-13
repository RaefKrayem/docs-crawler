"""Identity keys: two mentions with the same node type and key are one node (merge rule 1).

The normalization rules are in graph/ontology.md. A name the rules cannot turn into a key
(a "module" with spaces in it, a version with no number) raises InvalidNameError, so the
caller can reject that mention with the reason.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from docs_crawler.graph.ontology import (
    LANGUAGE_NAMES,
    LANGUAGES,
    WEB_FEATURE_KINDS,
    EdgeType,
    Language,
    NodeType,
)
from docs_crawler.processing.clean import Site

# A dotted code name: json.loads, Array.prototype.map, $ and _ allowed.
CODE_NAME = re.compile(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*")
CALL_SUFFIX = re.compile(r"\s*\(.*\)$")  # json.loads(s, *, cls=None) -> json.loads
PYTHON_VERSION = re.compile(r"(\d+)\.(\d+)")
JAVASCRIPT_VERSION = re.compile(r"\b(?:ES|ECMAScript)\s*(\d{1,4})\b", re.IGNORECASE)
FIRST_YEARLY_EDITION: Final = 6  # ES6 is ES2015; editions since then are named by year
LANGUAGE_BY_NAME: Final[dict[str, Language]] = {language: language for language in LANGUAGES}
MDN_LANGUAGES: Final[dict[str, Language]] = {
    "Web/JavaScript": "javascript",
    "Web/HTML": "html",
    "Web/HTTP": "http",
}


class InvalidNameError(ValueError):
    """A name that cannot become a node of its type; the message says why."""


@dataclass(frozen=True)
class NodeRef:
    """A node as identified by its type and key, with the name it is shown with."""

    type: NodeType
    key: str
    name: str
    props: Mapping[str, str] = field(default_factory=dict, hash=False, compare=False)


def page_language(site: Site, site_fields: Mapping[str, str]) -> Language | None:
    """The language a page documents, from its site and Phase 1 site fields.

    The testsite's demo pages are copies of Python docs pages (the graph-update demo).
    """
    if site in ("python_docs", "testsite"):
        return "python"
    if site == "devdocs":
        slug = site_fields.get("doc_slug", "")
        return next((lang for lang in ("python", "javascript") if slug.startswith(lang)), None)
    if site == "mdn":
        section = site_fields.get("section", "")
        return next(
            (lang for prefix, lang in MDN_LANGUAGES.items() if section.startswith(prefix)), None
        )
    return None


def node_ref(
    type_: NodeType, name: str, language: Language | None, props: Mapping[str, str] | None = None
) -> NodeRef:
    """The node a mention refers to; raises InvalidNameError if `name` has no key."""
    text = " ".join(name.replace("`", "").split())
    props = dict(props or {})
    if not text:
        raise InvalidNameError(f"{type_} has an empty name")
    if type_ == "Concept":
        concept = concept_name(text)
        return NodeRef(type_, f"concept:{concept}", concept, props)
    if type_ == "WebFeature":
        return web_feature(text, props)
    if type_ == "Language":
        lang = language_named(text)
        return NodeRef(type_, lang, LANGUAGE_NAMES[lang], props)
    if language is None:
        raise InvalidNameError(f"{type_} {text!r} is on a page of no known language")
    if type_ == "Version":
        number = version_number(text, language)
        return NodeRef(type_, f"{language}:{number}", number, props)
    if type_ == "Module" and language != "python":
        raise InvalidNameError(f"modules are Python only, not {language}")
    code = code_name(text, language)
    return NodeRef(type_, f"{language}:{code}", code, props)


def code_name(text: str, language: Language) -> str:
    name = CALL_SUFFIX.sub("", text)
    if language == "python":
        name = name.removeprefix("builtins.")
    if not CODE_NAME.fullmatch(name):
        raise InvalidNameError(f"{text!r} is not a code name")
    return name


def concept_name(text: str) -> str:
    """Lowercase and singular: "Event Loops" -> "event loop"."""
    *rest, last = text.lower().split()
    if last.endswith("ies") and len(last) > 4:
        last = last[:-3] + "y"
    elif last.endswith("s") and not last.endswith(("ss", "us", "is")) and len(last) > 3:
        last = last[:-1]
    return " ".join([*rest, last])


def language_named(text: str) -> Language:
    language = LANGUAGE_BY_NAME.get(text.lower())
    if language is None:
        raise InvalidNameError(f"{text!r} is not one of the languages {LANGUAGES}")
    return language


def version_number(text: str, language: Language) -> str:
    """Python: major.minor ("Python 3.12.1" -> "3.12"); JavaScript: "ES6" -> "ES2015"."""
    if language == "python":
        match = PYTHON_VERSION.search(text)
        if match:
            return f"{match[1]}.{match[2]}"
    elif language == "javascript":
        match = JAVASCRIPT_VERSION.search(text)
        if match:
            edition = int(match[1])
            year = edition if edition >= 2015 else 2009 + edition
            return f"ES{year}" if edition >= FIRST_YEARLY_EDITION else f"ES{edition}"
    raise InvalidNameError(f"{text!r} is not a {language} version")


HTTP_STATUS: Final = re.compile(r"[1-5]\d\d\b")  # "429", "429 too many requests"


def web_feature(text: str, props: dict[str, str]) -> NodeRef:
    kind = props.get("kind", "")
    if kind not in WEB_FEATURE_KINDS:
        raise InvalidNameError(f"web feature {text!r} has no valid kind ({kind!r})")
    name = text.lower().strip("<>/ ") if kind == "html_element" else text.lower()
    if not name:
        raise InvalidNameError(f"web feature {text!r} has an empty name")
    # Elements, attributes, headers and methods are single words; a status has its phrase
    # ("429 Too Many Requests"). A phrase of another kind is a description, not a feature.
    if kind != "http_status" and any(char.isspace() for char in name):
        raise InvalidNameError(f"{kind} {text!r} has spaces, so it is no such name")
    if kind == "http_status" and not HTTP_STATUS.match(name):
        raise InvalidNameError(f"http_status {text!r} does not start with a status code")
    return NodeRef("WebFeature", f"{kind}:{name}", name, props)


def structural_edges(node: NodeRef) -> list[tuple[EdgeType, NodeRef]]:
    """Edges that follow from the key alone, so code adds them, never the LLM.

    A top-level node is PART_OF its language (a module with no parent, a JavaScript
    global object, a web feature, a version); a dotted module is DEFINED_IN its parent.
    Other nodes reach their language through these.
    """
    prefix, _, name = node.key.partition(":")
    if node.type == "WebFeature":
        language: Language = "html" if prefix.startswith("html") else "http"
        return [("PART_OF", language_node(language))]
    lang = LANGUAGE_BY_NAME.get(prefix)
    if lang is None:
        return []
    if node.type == "Module" and "." in name:
        parent = name.rsplit(".", 1)[0]
        return [("DEFINED_IN", NodeRef("Module", f"{lang}:{parent}", parent))]
    top_level = node.type in ("Module", "Version") or (
        node.type == "Class" and lang == "javascript" and "." not in name
    )
    return [("PART_OF", language_node(lang))] if top_level else []


def language_node(language: Language) -> NodeRef:
    return NodeRef("Language", language, LANGUAGE_NAMES[language])
