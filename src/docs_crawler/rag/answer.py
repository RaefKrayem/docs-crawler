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

from docs_crawler.rag.search import HybridHit

MAX_QUOTE_WORDS: Final = 25

SYSTEM_PROMPT: Final = f"""\
You answer questions about programming documentation (Python, JavaScript, HTML, HTTP and \
web APIs) using only the numbered sources given with the question.

Rules:
- Use only what the sources say. Add nothing from your own knowledge.
- If the sources do not answer the question, set answerable to false and give no sentences.
- Answer in at most 6 short sentences, in English.
- Every sentence cites at least one source: the source's number and a quote that supports \
the sentence. A quote is one continuous piece of that source, copied word for word, at \
most {MAX_QUOTE_WORDS} words. Never join pieces with "..." or "…".
- Cite only the numbers in the list of sources. Put source numbers only in the citations, \
never in the sentence text.
- A question that compares two things, or asks for one thing's equivalent in another \
language, is answered by describing each side from its own sources: the sources need not \
state the comparison. When sources from several sites (Python docs, DevDocs, MDN) are \
relevant, use each of them.
"""

GRAPH_SYSTEM_PROMPT: Final = (
    SYSTEM_PROMPT
    + """\
- Graph facts, listed before the sources, were taken from the sources and link them: \
follow them to chain facts across pages (A raises B, B inherits from C). Each fact gives \
the sources that state it and, in quotes, the text of that source that states it. Cite \
those sources: the quoted text is copied from the source, so it can be your quote. Never \
cite the facts themselves. When a chain answers the question, cite a source for every step.
"""
)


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
