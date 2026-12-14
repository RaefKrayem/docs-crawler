"""The cited-answer prompt and the shape the LLM must answer in.

The prompt puts the fixed rules first, then the numbered sources, then the question: the
rules are the same for every question, so the provider can reuse them from its prompt
cache, and the question comes last, next to where the answer starts.

Qwen's strict JSON-schema mode needs every object closed to extra fields and every field
required, hence `extra="forbid"` on each model.
"""

from collections.abc import Sequence
from typing import Final

from pydantic import BaseModel, ConfigDict

from docs_crawler.prompts import load_prompt
from docs_crawler.rag.search import HybridHit

MAX_QUOTE_WORDS: Final = 25

SYSTEM_PROMPT: Final = load_prompt("answer.v1.md", max_quote_words=MAX_QUOTE_WORDS)
# GraphRAG adds rules for the graph facts listed before the sources.
GRAPH_SYSTEM_PROMPT: Final = SYSTEM_PROMPT + load_prompt("answer-graph-rules.v1.md")


class Citation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: int  # the source's number in the prompt, from 1
    quote: str


class Sentence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    citations: list[Citation]


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answerable: bool
    sentences: list[Sentence]


def user_message(question: str, sources: Sequence[HybridHit], facts: Sequence[str] = ()) -> str:
    """The graph facts if any, the numbered sources with their page and heading path, then
    the question."""
    parts = [
        f"[{number}] {source.url} ({' > '.join(source.heading_path)})\n{source.text}"
        for number, source in enumerate(sources, start=1)
    ]
    graph = "Graph facts:\n" + "\n".join(f"- {fact}" for fact in facts) + "\n\n" if facts else ""
    return graph + "Sources:\n\n" + "\n\n".join(parts) + f"\n\nQuestion: {question}"
