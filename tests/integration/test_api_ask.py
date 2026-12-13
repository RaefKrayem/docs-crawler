"""Asking through the API: the ask is saved and queued, private to who asked, rate limited."""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from redis import Redis
from sqlalchemy.orm import Session, sessionmaker

from docs_crawler.api.deps import get_model_job_deps
from docs_crawler.db.models import Ask
from docs_crawler.llm.jobs import ModelJob, ModelJobDeps
from docs_crawler.rag.asking import ask_job
from docs_crawler.rag.citations import CheckedAnswer, CheckedCitation, CheckedSentence

pytestmark = pytest.mark.integration

QUESTION = {"question": "How do I read a JSON file into a dict?"}


@pytest.fixture
def sent() -> list[ModelJob]:
    return []


@pytest.fixture(autouse=True)
def fake_queue(
    viewer: TestClient, admin: TestClient, session: Session, sent: list[ModelJob]
) -> None:
    """Both clients queue jobs into `sent` instead of RabbitMQ."""
    deps = ModelJobDeps(sessionmaker(), lambda job, delay: sent.append(job))  # only send is used
    for client in (viewer, admin):
        cast(FastAPI, client.app).dependency_overrides[get_model_job_deps] = lambda: deps


@pytest.fixture(autouse=True)
def forget_ask_limits(redis_client: Redis) -> Iterator[None]:
    yield
    keys = list(redis_client.scan_iter("ratelimit:ask:*"))
    if keys:
        redis_client.delete(*keys)


def ask(client: TestClient, **body: str) -> uuid.UUID:
    response = client.post("/api/ask", json={**QUESTION, **body})
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "pending"
    return uuid.UUID(response.json()["id"])


def test_a_question_is_saved_and_its_answer_job_queued(
    viewer: TestClient, sent: list[ModelJob]
) -> None:
    ask_id = ask(viewer, site="python_docs")

    assert sent == [ask_job(ask_id)]
    body = viewer.get(f"/api/ask/{ask_id}").json()
    assert (body["status"], body["question"], body["site"], body["mode"]) == (
        "pending",
        QUESTION["question"],
        "python_docs",
        "rag",
    )
    assert (body["answer"], body["retrieved"], body["answered_at"]) == (None, None, None)


def test_a_finished_ask_shows_its_cited_answer_and_sources(
    viewer: TestClient, session: Session
) -> None:
    ask_id = ask(viewer)
    citation = CheckedCitation(
        source=1,
        chunk_id=7,
        url="https://docs.python.org/3/library/json.html",
        heading_path=["json", "Basic Usage"],
        quote="Deserialize fp to a Python object",
    )
    answer = CheckedAnswer(
        sentences=[CheckedSentence(text="Use json.load.", citations=[citation])],
        removed=["citation in 'x': source 9 was not given"],
        refusal=None,
    )
    stored = session.get_one(Ask, ask_id)
    stored.status, stored.answer = "done", answer.model_dump(mode="json")
    stored.answered_at = datetime.now(UTC)
    stored.retrieved = [
        {
            "chunk_id": 7,
            "document_id": str(uuid.uuid4()),
            "url": citation.url,
            "site": "python_docs",
            "chunker": "section",
            "heading_path": ["json"],
            "keyword_rank": 1,
            "vector_rank": 1,
            "score": 0.03,
            "distance": 0.37,
            "source": 1,
        }
    ]
    session.flush()

    body = viewer.get(f"/api/ask/{ask_id}").json()

    assert body["status"] == "done"
    assert CheckedAnswer.model_validate(body["answer"]) == answer
    assert (body["retrieved"][0]["source"], body["retrieved"][0]["distance"]) == (1, 0.37)


def test_a_graph_question_is_queued_and_shows_its_subgraph(
    viewer: TestClient, session: Session, sent: list[ModelJob]
) -> None:
    ask_id = ask(viewer, mode="graph")
    assert sent == [ask_job(ask_id)]
    assert viewer.get(f"/api/ask/{ask_id}").json()["subgraph"] is None  # not answered yet

    stored = session.get_one(Ask, ask_id)
    stored.status, stored.answered_at = "refused", datetime.now(UTC)
    stored.subgraph = {
        "nodes": [{"id": 1, "type": "Function", "key": "python:f", "name": "f", "start": True}],
        "edges": [],
    }
    session.flush()

    body = viewer.get(f"/api/ask/{ask_id}").json()
    assert (body["mode"], body["subgraph"]["nodes"][0]["name"]) == ("graph", "f")


def test_an_ask_is_shown_only_to_who_asked_it_or_an_admin(
    viewer: TestClient, admin: TestClient
) -> None:
    viewers = ask(viewer)
    admins = ask(admin)

    assert admin.get(f"/api/ask/{viewers}").status_code == 200
    assert viewer.get(f"/api/ask/{admins}").status_code == 404
    assert viewer.get(f"/api/ask/{uuid.uuid4()}").status_code == 404


def test_too_many_questions_in_a_minute_are_refused(
    viewer: TestClient, sent: list[ModelJob]
) -> None:
    app = cast(FastAPI, viewer.app)
    app.state.api_settings = app.state.api_settings.model_copy(update={"asks_per_minute": 2})
    ask(viewer)
    ask(viewer)

    response = viewer.post("/api/ask", json=QUESTION)

    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) >= 1
    assert len(sent) == 2


def test_a_question_too_short_is_refused(viewer: TestClient) -> None:
    assert viewer.post("/api/ask", json={"question": "hi"}).status_code == 422


def test_asking_needs_a_login(viewer: TestClient) -> None:
    viewer.cookies.clear()
    assert viewer.post("/api/ask", json=QUESTION).status_code == 401
    assert viewer.get(f"/api/ask/{uuid.uuid4()}").status_code == 401
