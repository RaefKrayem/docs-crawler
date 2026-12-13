"""The checks on a cited answer, run on every answer before it is stored.

- a citation must name a source that was sent with the question;
- its quote must be in that source word for word (whitespace aside): a quote the model
  made up is a sign the citation is wrong, so the citation is removed, not repaired;
- a sentence left without a citation is dropped: every kept sentence can be traced to
  the documentation;
- source numbers the model wrote into a sentence ("... a file. [1]") are taken out of
  its text: the citations carry them;
- the answer is refused when the model says the sources do not answer the question, or
  when no sentence is left.

Each removal is kept with its reason, so the evaluation can count invalid citations.
"""

import re
from collections.abc import Sequence
from typing import Final

from pydantic import BaseModel

from docs_crawler.graph.checks import collapse
from docs_crawler.rag.answer import Answer, Citation
from docs_crawler.rag.search import HybridHit

# "[1]" or "[1, 2]" written into a sentence; the prompt asks for none, but some come anyway.
SOURCE_MARKER: Final = re.compile(r"\s*\[\d+(?:\s*,\s*\d+)*\]")
NOT_ANSWERABLE = "the sources do not answer the question"
NO_SENTENCE_LEFT = "no sentence of the answer kept a valid citation"


class CheckedCitation(BaseModel):
    source: int
    chunk_id: int
    url: str
    heading_path: list[str]
    quote: str


class CheckedSentence(BaseModel):
    text: str
    citations: list[CheckedCitation]


class CheckedAnswer(BaseModel):
    sentences: list[CheckedSentence]
    removed: list[str]  # what the checks took out, and why
    refusal: str | None  # set when the answer is refused


class CitationError(ValueError):
    """A citation that does not hold; the message says why."""


def check_answer(answer: Answer, sources: Sequence[HybridHit]) -> CheckedAnswer:
    removed: list[str] = []
    sentences: list[CheckedSentence] = []
    for sentence in answer.sentences:
        citations: list[CheckedCitation] = []
        for citation in sentence.citations:
            if any(kept.source == citation.source for kept in citations):
                continue  # the same source twice adds nothing
            try:
                citations.append(_checked(citation, sources))
            except CitationError as error:
                removed.append(f"citation in {sentence.text[:80]!r}: {error}")
        if citations:
            text = SOURCE_MARKER.sub("", sentence.text).strip()
            sentences.append(CheckedSentence(text=text, citations=citations))
        else:
            removed.append(f"sentence {sentence.text[:80]!r}: no valid citation")
    if not answer.answerable:
        return CheckedAnswer(sentences=[], removed=removed, refusal=NOT_ANSWERABLE)
    if not sentences:
        return CheckedAnswer(sentences=[], removed=removed, refusal=NO_SENTENCE_LEFT)
    return CheckedAnswer(sentences=sentences, removed=removed, refusal=None)


def _checked(citation: Citation, sources: Sequence[HybridHit]) -> CheckedCitation:
    if not 1 <= citation.source <= len(sources):
        raise CitationError(f"source {citation.source} was not given")
    source = sources[citation.source - 1]
    quote = collapse(citation.quote)
    if not quote or quote not in collapse(source.text):
        raise CitationError(f"quote {citation.quote[:80]!r} is not in source {citation.source}")
    return CheckedCitation(
        source=citation.source,
        chunk_id=source.chunk_id,
        url=source.url,
        heading_path=source.heading_path,
        quote=quote,
    )
