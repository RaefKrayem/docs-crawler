"""The answer_question job: search, refuse or ask, check the citations, store the result.

The test chunks get hand-made vectors around one axis, so they are the question's nearest
neighbours even in a database full of real chunks, whose vectors point elsewhere.
"""

import hashlib
import math
import random
import string
import uuid
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from typing import Any

import pytest
from redis import Redis
from sqlalchemy.orm import Session, sessionmaker

from docs_crawler.db.models import EMBED_DIM, Ask, AskMode, Chunk
from docs_crawler.db.repository import save_document, upsert_page
from docs_crawler.graph.keys import node_ref
from docs_crawler.graph.retrieval import GraphQuestion, Subgraph
from docs_crawler.graph.store import EdgeMention, store_facts
from docs_crawler.llm.interface import ChatModel
from docs_crawler.processing.blocks import Block, ParagraphBlock
from docs_crawler.processing.hashing import content_hash
from docs_crawler.processing.schema import CleanDocument, document_id
from docs_crawler.rag.answer import Answer, Citation, Sentence
from docs_crawler.rag.asking import (
    TOO_FAR,
    AskDeps,
    AskNotFoundError,
    answer_question,
    mark_failed,
)
from docs_crawler.rag.citations import NOT_ANSWERABLE, CheckedAnswer

pytestmark = pytest.mark.integration

FAKE_MODEL = "fake-embed-ask"


def axis(weight: float) -> list[float]:
    """A length-1 vector at cosine `weight` from the question's vector (the first axis)."""
    vector = [0.0] * EMBED_DIM
    vector[0], vector[1] = weight, math.sqrt(1 - weight**2)
    return vector


class FakeEmbedder:
    model = FAKE_MODEL
    dimensions = EMBED_DIM

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        raise AssertionError("asking embeds questions only")

    def embed_query(self, text: str) -> list[float]:
        return axis(1.0)


class FakeChat:
    """A stand-in for Qwen that gives one fixed answer and keeps the messages it got."""

    model = "fake-answer"

    def __init__(self, answer: Answer) -> None:
        self.answer = answer
        self.users: list[str] = []

    def structured(self, purpose: str, system: str, user: str, schema: type[Any]) -> Any:
        assert (purpose, schema) == ("answer", Answer)
        self.users.append(user)
        return self.answer


@pytest.fixture
def marker() -> str:
    """A word no real chunk contains."""
    return "zq" + "".join(random.choices(string.ascii_lowercase, k=10))


@pytest.fixture(autouse=True)
def forget_cached_questions(redis_client: Redis) -> Iterator[None]:
    yield
    keys = list(redis_client.scan_iter(f"query-embedding:{FAKE_MODEL}:*"))
    if keys:
        redis_client.delete(*keys)


def deps_for(session: Session, redis: Redis, chat: ChatModel) -> AskDeps:
    factory = sessionmaker(bind=session.connection(), join_transaction_mode="create_savepoint")
    return AskDeps(factory, chat, FakeEmbedder(), redis, max_distance=0.5)


def save_chunk(session: Session, words: str, embedding: list[float]) -> int:
    """A current section chunk of a new Python docs page; returns its id."""
    url = f"https://docs.python.org/3/test/{uuid.uuid4().hex}.html"
    page_id = upsert_page(session, site="python_docs", url=url)
    blocks: list[Block] = [ParagraphBlock(heading_path=["test"], text=words)]
    document = CleanDocument(
        id=document_id(url, 1),
        url=url,
        site="python_docs",
        title="test",
        blocks=blocks,
        content_hash=content_hash("test", blocks),
        crawled_at=datetime(2026, 12, 13, tzinfo=UTC),
        version=1,
        site_fields={"module": "json", "docs_version": "3.15.2"},
    )
    save_document(session, page_id, document)
    chunk = Chunk(
        document_id=document.id,
        page_id=page_id,
        version=1,
        site="python_docs",
        url=url,
        chunker="section",
        position=0,
        heading_path=["test"],
        text=words,
        text_hash=hashlib.sha256(words.encode()).hexdigest(),
        token_estimate=10,
        embedding=embedding,
    )
    session.add(chunk)
    session.flush()
    return chunk.id


def new_ask(session: Session, question: str, mode: AskMode = "rag") -> uuid.UUID:
    ask = Ask(question=question, mode=mode)
    session.add(ask)
    session.flush()
    return ask.id


def stored(session: Session, ask_id: uuid.UUID) -> Ask:
    session.expire_all()
    return session.get_one(Ask, ask_id)


def cited(text: str, source: int, quote: str) -> Sentence:
    return Sentence(text=text, citations=[Citation(source=source, quote=quote)])


def test_a_good_answer_is_stored_with_its_checked_citations(
    session: Session, redis_client: Redis, marker: str
) -> None:
    chunk_id = save_chunk(session, f"{marker} reads a JSON document into a dict.", axis(1.0))
    ask_id = new_ask(session, f"how does {marker} read JSON?")
    chat = FakeChat(
        Answer(
            answerable=True,
            sentences=[
                cited("It reads JSON into a dict.", 1, "reads a JSON document into a dict"),
                cited("It also writes YAML.", 9, "writes YAML"),  # source 9 was never sent
            ],
        )
    )

    result = answer_question(ask_id, deps_for(session, redis_client, chat))

    ask = stored(session, ask_id)
    assert (result.status, ask.status, ask.refusal_reason, ask.error) == (
        "done",
        "done",
        None,
        None,
    )
    answer = CheckedAnswer.model_validate(ask.answer)
    [sentence] = answer.sentences
    assert (sentence.text, sentence.citations[0].chunk_id) == (
        "It reads JSON into a dict.",
        chunk_id,
    )
    assert answer.removed == [
        "citation in 'It also writes YAML.': source 9 was not given",
        "sentence 'It also writes YAML.': no valid citation",
    ]
    assert ask.retrieved is not None
    first = ask.retrieved[0]
    assert (first["chunk_id"], first["source"], first["vector_rank"]) == (chunk_id, 1, 1)
    assert "text" not in first
    assert chat.users[0].startswith("Sources:\n\n[1] https://docs.python.org/3/test/")
    assert ask.answered_at is not None


def test_a_question_far_from_every_chunk_is_refused_without_asking_the_model(
    session: Session, redis_client: Redis, marker: str
) -> None:
    save_chunk(session, f"{marker} is about something else", axis(0.3))  # distance 0.7
    ask_id = new_ask(session, f"what is {marker}?")
    chat = FakeChat(Answer(answerable=True, sentences=[]))

    result = answer_question(ask_id, deps_for(session, redis_client, chat))

    ask = stored(session, ask_id)
    assert (result.status, result.sources, chat.users) == ("refused", 0, [])
    assert (ask.status, ask.refusal_reason, ask.answer) == ("refused", TOO_FAR, None)
    assert ask.retrieved is not None
    assert all(hit["source"] is None for hit in ask.retrieved)


def test_the_answer_is_refused_when_the_model_says_the_sources_do_not_answer(
    session: Session, redis_client: Redis, marker: str
) -> None:
    save_chunk(session, f"{marker} handles dates", axis(1.0))
    ask_id = new_ask(session, f"can {marker} parse JSON?")
    chat = FakeChat(Answer(answerable=False, sentences=[]))

    answer_question(ask_id, deps_for(session, redis_client, chat))

    ask = stored(session, ask_id)
    assert (ask.status, ask.refusal_reason) == ("refused", NOT_ANSWERABLE)
    assert len(chat.users) == 1


def test_a_finished_ask_is_not_answered_again(
    session: Session, redis_client: Redis, marker: str
) -> None:
    save_chunk(session, f"{marker} reads JSON", axis(1.0))
    ask_id = new_ask(session, f"what does {marker} read?")
    chat = FakeChat(Answer(answerable=True, sentences=[cited("JSON.", 1, "reads JSON")]))
    deps = deps_for(session, redis_client, chat)

    answer_question(ask_id, deps)
    again = answer_question(ask_id, deps)

    assert (again.status, len(chat.users)) == ("done", 1)


def test_a_failed_ask_says_so_and_can_be_answered_again(
    session: Session, redis_client: Redis, marker: str
) -> None:
    save_chunk(session, f"{marker} reads JSON", axis(1.0))
    ask_id = new_ask(session, f"what does {marker} read?")
    deps = deps_for(session, redis_client, FakeChat(Answer(answerable=False, sentences=[])))

    mark_failed(deps.session_factory, ask_id, "the answer job failed")
    assert (stored(session, ask_id).status, stored(session, ask_id).error) == (
        "failed",
        "the answer job failed",
    )

    answer_question(ask_id, deps)  # an admin sent the dead letter back
    ask = stored(session, ask_id)
    assert (ask.status, ask.error) == ("refused", None)


def test_an_unknown_ask_is_an_error(session: Session, redis_client: Redis) -> None:
    deps = deps_for(session, redis_client, FakeChat(Answer(answerable=False, sentences=[])))
    with pytest.raises(AskNotFoundError):
        answer_question(uuid.uuid4(), deps)


class GraphChat:
    """A stand-in for Qwen in graph mode: names the entities, then answers."""

    model = "fake-answer"

    def __init__(self, found: GraphQuestion, answer: Answer) -> None:
        self.found, self.answer = found, answer
        self.users: list[str] = []

    def structured(self, purpose: str, system: str, user: str, schema: type[Any]) -> Any:
        assert purpose == "answer"
        self.users.append(user)
        return self.found if schema is GraphQuestion else self.answer


def test_graph_mode_answers_from_the_chunks_behind_a_chain_of_facts(
    session: Session, redis_client: Redis, marker: str
) -> None:
    load = node_ref("Function", f"{marker}.load", "python")
    decode = node_ref("Class", f"{marker}.DecodeError", "python")
    base = node_ref("Class", f"{marker}.BaseError", "python")
    raises_text = f"{marker}.load raises {marker}.DecodeError on bad input."
    inherits_text = f"{marker}.DecodeError is a subclass of {marker}.BaseError."
    raises_chunk = save_chunk(session, raises_text, axis(0.9))
    # Too far from the question for search alone (distance 0.7): only the graph finds it.
    far_chunk = save_chunk(session, inherits_text, axis(0.3))
    edges = [
        (raises_chunk, EdgeMention("RAISES", load, decode, raises_text, strength=9)),
        (far_chunk, EdgeMention("INHERITS_FROM", decode, base, inherits_text, strength=10)),
    ]
    for chunk_id, edge in edges:
        store_facts(session, session.get_one(Chunk, chunk_id), [], [edge])
    ask_id = new_ask(session, f"what is the base class of what {marker}.load raises?", "graph")
    chat = GraphChat(
        GraphQuestion(entities=[load.name], relations=["RAISES", "INHERITS_FROM"]),
        Answer(
            answerable=True,
            sentences=[
                cited("It raises DecodeError.", 1, "raises"),
                cited("DecodeError is a subclass of BaseError.", 2, "is a subclass of"),
            ],
        ),
    )

    result = answer_question(ask_id, deps_for(session, redis_client, chat))

    ask = stored(session, ask_id)
    assert (result.status, result.removed) == ("done", 0)
    answer = CheckedAnswer.model_validate(ask.answer)
    assert [s.citations[0].chunk_id for s in answer.sentences] == [raises_chunk, far_chunk]
    assert chat.users[1].startswith(
        f"Graph facts:\n- {load.name} (Function) RAISES {decode.name} (Class). "
        f'source 1 says "{raises_text}"\n'
        f"- {decode.name} (Class) INHERITS_FROM {base.name} (Class). "
        f'source 2 says "{inherits_text}"\n\nSources:'
    )
    subgraph = Subgraph.model_validate(ask.subgraph)
    assert {n.name: n.start for n in subgraph.nodes} == {
        load.name: True,
        decode.name: False,
        base.name: False,
    }
    assert [(e.type, e.confidence) for e in subgraph.edges] == [
        ("RAISES", 0.9),
        ("INHERITS_FROM", 1.0),
    ]
    assert ask.retrieved is not None
    far = next(hit for hit in ask.retrieved if hit["chunk_id"] == far_chunk)
    assert (far["source"], far["vector_rank"], round(float(str(far["distance"])), 2)) == (
        2,
        None,
        0.7,
    )


def test_graph_mode_with_no_entity_found_and_no_close_chunk_is_refused(
    session: Session, redis_client: Redis, marker: str
) -> None:
    save_chunk(session, f"{marker} is about something else", axis(0.3))
    ask_id = new_ask(session, f"what is {marker}?", "graph")
    chat = GraphChat(
        GraphQuestion(entities=[f"{marker}-nothing"], relations=[]),
        Answer(answerable=True, sentences=[]),
    )

    result = answer_question(ask_id, deps_for(session, redis_client, chat))

    ask = stored(session, ask_id)
    assert (result.status, ask.refusal_reason, len(chat.users)) == ("refused", TOO_FAR, 1)
    assert ask.subgraph == {"nodes": [], "edges": []}
