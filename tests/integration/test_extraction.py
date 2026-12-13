"""Extracting one chunk's facts: checked, stored with evidence, cached, safe to run twice."""

import hashlib
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from docs_crawler.db.models import (
    Chunk,
    ExtractionCache,
    KgEdge,
    KgEvidence,
    KgNode,
    RejectedExtraction,
)
from docs_crawler.db.repository import save_document, upsert_page
from docs_crawler.extract_pending import pending_chunks
from docs_crawler.graph.answer import ExtractedEdge, ExtractedNode, Extraction
from docs_crawler.graph.extraction import (
    ChunkNotFoundError,
    ExtractDeps,
    extract_chunk,
    is_index_page,
)
from docs_crawler.processing.blocks import Block, ParagraphBlock
from docs_crawler.processing.clean import Site
from docs_crawler.processing.hashing import content_hash
from docs_crawler.processing.schema import CleanDocument, document_id

pytestmark = pytest.mark.integration

TEXT = (
    "json.loads(s) deserializes s to a Python object. If the data being deserialized is "
    "not a valid JSON document, a JSONDecodeError will be raised."
)
SPAN = "a JSONDecodeError will be raised"


def node(type_: Any, name: str, span: str, **fields: Any) -> ExtractedNode:
    values: dict[str, Any] = {"function_kind": None, "web_feature_kind": None}
    values |= {"is_exception": None, **fields}
    return ExtractedNode(type=type_, name=name, description=f"{name}.", span=span, **values)


def raises(strength: int = 9, span: str = SPAN) -> ExtractedEdge:
    return ExtractedEdge(
        type="RAISES",
        source="json.loads",
        source_type="Function",
        target="json.JSONDecodeError",
        target_type="Class",
        description="json.loads raises JSONDecodeError on invalid JSON.",
        strength=strength,
        span=span,
        condition="the data is not a valid JSON document",
    )


GOOD = Extraction(
    nodes=[
        node("Function", "json.loads", "json.loads(s) deserializes s", function_kind="function"),
        node("Class", "json.JSONDecodeError", SPAN, is_exception=True),
    ],
    edges=[raises()],
)


class FakeChat:
    """A stand-in for Qwen that gives one fixed answer and counts the calls."""

    model = "fake-extract"

    def __init__(self, answer: Extraction) -> None:
        self.answer = answer
        self.users: list[str] = []

    def structured(self, purpose: str, system: str, user: str, schema: type[Any]) -> Any:
        assert (purpose, schema) == ("extract", Extraction)
        self.users.append(user)
        return self.answer


def deps_for(session: Session, chat: FakeChat) -> ExtractDeps:
    factory = sessionmaker(bind=session.connection(), join_transaction_mode="create_savepoint")
    return ExtractDeps(factory, chat)


def save_chunk(
    session: Session,
    *,
    text: str = TEXT,
    site: Site = "python_docs",
    name: str | None = None,
    chunker: str = "section",
    position: int = 0,
    is_current: bool = True,
) -> Chunk:
    """A chunk of a new document of its own, with a unique text no other test caches."""
    text = f"{text} ({uuid4().hex})"
    base = {"python_docs": "https://docs.python.org/3/test/", "mdn": "https://mdn.test/"}
    url = f"{base[site]}{name or uuid4().hex}.html"
    page_id = upsert_page(session, site=site, url=url)
    blocks: list[Block] = [ParagraphBlock(heading_path=["json"], text=text)]
    fields = {"module": "json", "docs_version": "3.15.2"} if site == "python_docs" else {}
    if site == "mdn":
        fields = {"section": "Web/JavaScript/Reference"}
    document = CleanDocument(
        id=document_id(url, 1),
        url=url,
        site=site,
        title="json",
        blocks=blocks,
        content_hash=content_hash("json", blocks),
        crawled_at=datetime(2026, 12, 12, tzinfo=UTC),
        version=1,
        site_fields=fields,
    )
    save_document(session, page_id, document)
    chunk = Chunk(
        document_id=document.id,
        page_id=page_id,
        version=1,
        site=site,
        url=url,
        chunker=chunker,
        position=position,
        heading_path=["json"],
        text=text,
        text_hash=hashlib.sha256(text.encode()).hexdigest(),
        token_estimate=40,
        is_current=is_current,
    )
    session.add(chunk)
    session.flush()
    return chunk


def evidence_of(session: Session, chunk: Chunk) -> list[tuple[str, str, int | None]]:
    """(what, key or edge type, strength) of each piece of the chunk's evidence."""
    rows = session.execute(
        select(KgNode.key, KgEdge.type, KgEvidence.strength)
        .select_from(KgEvidence)
        .outerjoin(KgNode, KgNode.id == KgEvidence.node_id)
        .outerjoin(KgEdge, KgEdge.id == KgEvidence.edge_id)
        .where(KgEvidence.chunk_id == chunk.id)
    )
    return sorted(
        ("node", key, strength) if key else ("edge", edge, strength) for key, edge, strength in rows
    )


def rejections(session: Session, chunk: Chunk) -> list[str]:
    return list(
        session.scalars(
            select(RejectedExtraction.reason).where(RejectedExtraction.chunk_id == chunk.id)
        )
    )


def test_the_checked_facts_are_stored_with_their_evidence(session: Session) -> None:
    chunk = save_chunk(session, position=3)
    chat = FakeChat(GOOD)

    result = extract_chunk(chunk.id, deps_for(session, chat))

    assert (result.nodes, result.edges, result.rejected, result.cached) == (2, 1, 0, False)
    known = "Known facts about this page: Language Python; Module json; Version 3.15\n"
    assert chat.users[0].startswith(known)
    assert evidence_of(session, chunk) == [
        ("edge", "RAISES", 9),
        ("node", "python:json.JSONDecodeError", None),
        ("node", "python:json.loads", None),
    ]
    session.refresh(chunk)
    assert chunk.extracted_at is not None


def test_the_first_chunk_also_holds_the_site_field_facts(session: Session) -> None:
    chunk = save_chunk(session, position=0)
    extract_chunk(chunk.id, deps_for(session, FakeChat(Extraction(nodes=[], edges=[]))))

    assert ("node", "python:3.15", None) in evidence_of(session, chunk)
    assert ("node", "python:json", None) in evidence_of(session, chunk)


def test_bad_items_are_stored_as_rejections_and_the_good_kept(session: Session) -> None:
    chunk = save_chunk(session, position=1)
    answer = GOOD.model_copy(update={"edges": [raises(), raises(strength=11, span="made up")]})

    result = extract_chunk(chunk.id, deps_for(session, FakeChat(answer)))

    assert (result.edges, result.rejected) == (1, 1)
    assert rejections(session, chunk) == ["strength 11 is not between 1 and 10"]
    assert ("edge", "RAISES", 9) in evidence_of(session, chunk)


def test_a_second_run_uses_the_cache_and_keeps_the_same_rows(session: Session) -> None:
    chunk = save_chunk(session, position=1)
    chat = FakeChat(GOOD.model_copy(update={"edges": [raises(), raises(strength=0)]}))
    deps = deps_for(session, chat)

    extract_chunk(chunk.id, deps)
    first = (evidence_of(session, chunk), rejections(session, chunk))
    again = extract_chunk(chunk.id, deps)

    assert again.cached and len(chat.users) == 1
    assert (evidence_of(session, chunk), rejections(session, chunk)) == first
    cached = session.scalar(
        select(func.count())
        .select_from(ExtractionCache)
        .where(ExtractionCache.text_hash == chunk.text_hash, ExtractionCache.model == chat.model)
    )
    assert cached == 1


@pytest.mark.parametrize(
    "fields",
    [
        {"chunker": "window"},
        {"is_current": False},
        {"name": "genindex-A"},
        {"name": "py-modindex"},
    ],
)
def test_chunks_not_to_extract_are_marked_done_without_a_call(
    session: Session, fields: dict[str, Any]
) -> None:
    chunk = save_chunk(session, **fields)
    chat = FakeChat(GOOD)

    result = extract_chunk(chunk.id, deps_for(session, chat))

    assert result.skipped and chat.users == []
    assert evidence_of(session, chunk) == []
    session.refresh(chunk)
    assert chunk.extracted_at is not None


def test_a_chunk_replaced_while_the_model_answers_stores_no_facts(session: Session) -> None:
    chunk = save_chunk(session)

    class ReplacedDuringCall(FakeChat):
        """The index job makes a newer version current while the model is answering."""

        def structured(self, purpose: str, system: str, user: str, schema: type[Any]) -> Any:
            session.execute(update(Chunk).where(Chunk.id == chunk.id).values(is_current=False))
            return super().structured(purpose, system, user, schema)

    extract_chunk(chunk.id, deps_for(session, ReplacedDuringCall(GOOD)))

    session.expire_all()
    assert evidence_of(session, chunk) == []
    assert session.get_one(Chunk, chunk.id).extracted_at is not None


def test_an_unknown_chunk_is_an_error(session: Session) -> None:
    with pytest.raises(ChunkNotFoundError):
        extract_chunk(-1, deps_for(session, FakeChat(GOOD)))


def test_index_pages_are_recognised_by_url() -> None:
    assert is_index_page("https://docs.python.org/3/genindex-all.html")
    assert is_index_page("https://docs.python.org/3/genindex.html")
    assert is_index_page("https://docs.python.org/3/py-modindex.html")
    assert not is_index_page("https://docs.python.org/3/library/json.html")


def test_pending_chunks_go_python_first_and_skip_what_is_not_extracted(
    session: Session,
) -> None:
    mdn = save_chunk(session, site="mdn")
    python = save_chunk(session)
    skipped = [
        save_chunk(session, chunker="window"),
        save_chunk(session, is_current=False),
        save_chunk(session, name="genindex-B"),
    ]
    done = save_chunk(session)
    extract_chunk(done.id, deps_for(session, FakeChat(GOOD)))

    pending = [chunk_id for chunk_id, _ in pending_chunks(session, ["python_docs", "mdn"], None)]

    ours = [c for c in pending if c in {mdn.id, python.id, done.id, *(s.id for s in skipped)}]
    assert ours == [python.id, mdn.id]
    # One of ours is pending, so even an empty database has enough rows for the limit.
    assert len(pending_chunks(session, ["python_docs"], 1)) == 1
