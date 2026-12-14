"""The extraction prompt: the rules in the system message (prompts/extract.v1.md), the
chunk in the user message.

The system message is the same for every chunk, so Qwen's automatic prompt cache bills it
at the cached-input price after the first call; everything that changes per chunk goes in
the user message. The type lists come from graph/ontology.py, so the prompt and the
checks cannot drift apart.
"""

from collections.abc import Sequence
from typing import Final

from docs_crawler.graph.ontology import EDGE_ENDPOINTS, WEB_FEATURE_KINDS
from docs_crawler.graph.store import NodeMention
from docs_crawler.prompts import load_prompt


def _endpoints() -> str:
    return "\n".join(
        f"- {edge}: from {' or '.join(sorted(sources))} to {' or '.join(sorted(targets))}"
        for edge, (sources, targets) in EDGE_ENDPOINTS.items()
        if edge != "PART_OF"  # made by code from the keys, never by the LLM
    )


SYSTEM_PROMPT: Final = load_prompt(
    "extract.v1.md",
    edge_endpoints=_endpoints(),
    web_feature_kinds=", ".join(WEB_FEATURE_KINDS),
)


def user_message(chunk_text: str, known: Sequence[NodeMention]) -> str:
    """The page's known facts (from Phase 1 site fields), then the chunk."""
    facts = "; ".join(f"{m.node.type} {m.node.name}" for m in known) or "none"
    return f"Known facts about this page: {facts}\n\nText:\n{chunk_text}"
