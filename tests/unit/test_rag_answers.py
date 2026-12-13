"""Cited answers without a database: the citation checks, the choice of sources, the prompt."""

import uuid

from docs_crawler.processing.clean import Site
from docs_crawler.rag.answer import Answer, Citation, Sentence, user_message
from docs_crawler.rag.asking import choose_sources
from docs_crawler.rag.citations import NO_SENTENCE_LEFT, NOT_ANSWERABLE, check_answer
from docs_crawler.rag.search import HybridHit

JSON_TEXT = (
    "json.load(fp) deserializes fp, a text file\ncontaining a JSON document, to a Python object."
)


def hit(
    chunk_id: int, site: Site = "python_docs", distance: float = 0.3, text: str = ""
) -> HybridHit:
    return HybridHit(
        chunk_id=chunk_id,
        document_id=uuid.uuid4(),
        url=f"https://example.test/{chunk_id}",
        site=site,
        chunker="section",
        heading_path=["json", "Basic Usage"],
        text=text or f"chunk {chunk_id}",
        keyword_rank=None,
        vector_rank=chunk_id,
        score=1 / (60 + chunk_id),
        distance=distance,
    )


def sentence(text: str, *citations: tuple[int, str]) -> Sentence:
    return Sentence(text=text, citations=[Citation(source=s, quote=q) for s, q in citations])


# --- citation checks ---


def test_a_citation_quoting_its_source_is_kept_with_the_chunk_it_points_to() -> None:
    sources = [hit(41, text=JSON_TEXT)]
    answer = Answer(
        answerable=True,
        sentences=[
            sentence("json.load reads a file.", (1, "a text file containing a JSON document"))
        ],
    )
    checked = check_answer(answer, sources)
    assert checked.refusal is None
    assert checked.removed == []
    [kept] = checked.sentences
    assert (kept.text, kept.citations[0].chunk_id, kept.citations[0].url) == (
        "json.load reads a file.",
        41,
        "https://example.test/41",
    )


def test_a_citation_to_a_source_that_was_not_given_is_removed() -> None:
    sources = [hit(1, text=JSON_TEXT)]
    answer = Answer(
        answerable=True,
        sentences=[
            sentence("Kept.", (1, "to a Python object"), (7, "anything")),
            sentence("Dropped.", (2, "to a Python object")),
        ],
    )
    checked = check_answer(answer, sources)
    assert [s.text for s in checked.sentences] == ["Kept."]
    assert [c.source for c in checked.sentences[0].citations] == [1]
    assert checked.removed == [
        "citation in 'Kept.': source 7 was not given",
        "citation in 'Dropped.': source 2 was not given",
        "sentence 'Dropped.': no valid citation",
    ]


def test_a_made_up_or_joined_quote_removes_the_citation() -> None:
    sources = [hit(1, text=JSON_TEXT)]
    answer = Answer(
        answerable=True,
        sentences=[
            sentence("Kept.", (1, "to a Python object")),
            sentence("Invented.", (1, "json.load returns a dict")),
            sentence("Joined.", (1, "json.load(fp) ... to a Python object")),
        ],
    )
    checked = check_answer(answer, sources)
    assert [s.text for s in checked.sentences] == ["Kept."]
    assert len(checked.removed) == 4  # two citations, then their two sentences


def test_the_same_source_twice_in_a_sentence_is_kept_once() -> None:
    sources = [hit(1, text=JSON_TEXT)]
    answer = Answer(
        answerable=True,
        sentences=[sentence("Once.", (1, "to a Python object"), (1, "a text file"))],
    )
    assert len(check_answer(answer, sources).sentences[0].citations) == 1


def test_source_numbers_written_into_a_sentence_are_taken_out() -> None:
    answer = Answer(
        answerable=True,
        sentences=[
            sentence("json.load reads a file [1, 2]. It decodes JSON. [1]", (1, "a text file"))
        ],
    )
    [kept] = check_answer(answer, [hit(1, text=JSON_TEXT)]).sentences
    assert kept.text == "json.load reads a file. It decodes JSON."


def test_the_answer_is_refused_when_the_model_finds_no_answer() -> None:
    answer = Answer(answerable=False, sentences=[sentence("Guess.", (1, "to a Python object"))])
    checked = check_answer(answer, [hit(1, text=JSON_TEXT)])
    assert (checked.refusal, checked.sentences) == (NOT_ANSWERABLE, [])


def test_the_answer_is_refused_when_no_sentence_keeps_a_citation() -> None:
    answer = Answer(answerable=True, sentences=[sentence("Unsupported.", (1, "not there"))])
    checked = check_answer(answer, [hit(1, text=JSON_TEXT)])
    assert (checked.refusal, checked.sentences) == (NO_SENTENCE_LEFT, [])


# --- choosing the sources ---


def test_no_sources_when_even_the_closest_chunk_is_too_far() -> None:
    assert choose_sources([hit(1, distance=0.6), hit(2, distance=0.9)], max_distance=0.5) == []


def test_at_most_eight_sources_in_fused_order() -> None:
    hits = [hit(i) for i in range(1, 21)]
    assert [h.chunk_id for h in choose_sources(hits, max_distance=0.5)] == list(range(1, 9))


def test_each_site_with_a_close_chunk_gets_its_best_two_in() -> None:
    hits = [hit(i) for i in range(1, 11)] + [hit(i, site="mdn") for i in (11, 12, 13)]
    chosen = [h.chunk_id for h in choose_sources(hits, max_distance=0.5)]
    assert chosen == [1, 2, 3, 4, 5, 6, 11, 12]


def test_a_site_without_a_close_chunk_gets_no_place_kept() -> None:
    hits = [hit(i) for i in range(1, 11)] + [hit(11, site="mdn", distance=0.8)]
    assert 11 not in [h.chunk_id for h in choose_sources(hits, max_distance=0.5)]


# --- the prompt ---


def test_the_sources_are_numbered_with_their_page_and_heading_then_the_question() -> None:
    message = user_message("How do I read JSON?", [hit(5, text="first"), hit(6, text="second")])
    assert message == (
        "Sources:\n\n"
        "[1] https://example.test/5 (json > Basic Usage)\nfirst\n\n"
        "[2] https://example.test/6 (json > Basic Usage)\nsecond\n\n"
        "Question: How do I read JSON?"
    )


def test_graph_facts_come_before_the_sources() -> None:
    message = user_message(
        "What does json.loads raise?",
        [hit(5, text="first")],
        ["json.loads (Function) RAISES json.JSONDecodeError (Class) [sources 1]"],
    )
    assert message.startswith(
        "Graph facts:\n- json.loads (Function) RAISES json.JSONDecodeError (Class) [sources 1]"
        "\n\nSources:\n\n[1] https://example.test/5"
    )
