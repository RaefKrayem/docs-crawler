"""Facts the Phase 1 extractors already found with selectors, as graph nodes (no LLM).

The spec asks to reuse these instead of asking the LLM again: the Python docs `module`
and `docs_version`, DevDocs `doc_slug` and `doc_version`, and MDN's `section`. They are
stored as evidence of the page's first chunk; the LLM gets them as known facts.
"""

import logging
from collections.abc import Mapping

from pydantic import TypeAdapter
from sqlalchemy.orm import Session

from docs_crawler.db.models import Chunk
from docs_crawler.graph.keys import InvalidNameError, node_ref, page_language
from docs_crawler.graph.ontology import NodeType
from docs_crawler.graph.store import NodeMention, store_facts
from docs_crawler.processing.clean import Site

logger = logging.getLogger(__name__)

# (site field, node type) pairs read per site; the language comes from the page itself.
SITE_FIELD_NODES: dict[Site, tuple[tuple[str, NodeType], ...]] = {
    "python_docs": (("module", "Module"), ("docs_version", "Version")),
    "devdocs": (("doc_version", "Version"),),
    "mdn": (),
    "testsite": (),
}
LANGUAGE_FIELD: dict[Site, str] = {"devdocs": "doc_slug", "mdn": "section"}


def site_fact_mentions(site: Site, site_fields: Mapping[str, str]) -> list[NodeMention]:
    """The page's language and the nodes its site fields name; a bad value is skipped."""
    language = page_language(site, site_fields)
    if language is None:
        return []
    field = LANGUAGE_FIELD.get(site)
    span = f"{field}: {site_fields[field]}" if field else f"site: {site}"
    mentions = [NodeMention(node_ref("Language", language, language), language, span)]
    for name, node_type in SITE_FIELD_NODES[site]:
        value = site_fields.get(name)
        if not value:
            continue
        try:
            ref = node_ref(node_type, value, language)
        except InvalidNameError as error:
            logger.warning("site field %s=%r skipped: %s", name, value, error)
            continue
        mentions.append(NodeMention(ref, value, f"{name}: {value}"))
    return mentions


def store_site_facts(session: Session, chunk: Chunk, site_fields: Mapping[str, str]) -> None:
    """Write the page's site-field facts as evidence of `chunk` (its first one)."""
    site = TypeAdapter(Site).validate_python(chunk.site)
    store_facts(session, chunk, site_fact_mentions(site, site_fields), [])
