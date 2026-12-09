"""Model jobs share the dead-letter queue with crawl jobs, known by their job key, and fail
like crawl jobs: backoff, Retry-After, dead letters, admin retry."""

import random
from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from docs_crawler.crawler.pipeline import (
    DeadLetterAlreadyRetriedError,
    DeadLetterRetryError,
    RetryPolicy,
)
from docs_crawler.crawler.retry import Outcome
from docs_crawler.db.models import DeadLetter
from docs_crawler.db.repository import create_crawl, save_dead_letter, save_model_dead_letter
from docs_crawler.llm.errors import ModelCallError, ModelNotConfiguredError, ModelRateLimitedError
from docs_crawler.llm.jobs import (
    JobOutcome,
    ModelJob,
    ModelJobDeps,
    give_up,
    retry_model_dead_letter,
    run_model_job,
)

pytestmark = pytest.mark.integration

URL = "https://docs.python.org/3/library/json.html"


def save(session: Session, error: str = "HTTP 503") -> bool:
    return save_model_dead_letter(
        session,
        kind="index",
        job_key="document:d-1",
        url=URL,
        error=error,
        attempts=4,
        payload={"args": {"document_id": "d-1"}},
    )


def letters(session: Session) -> list[DeadLetter]:
    session.expire_all()
    return list(session.scalars(select(DeadLetter).where(DeadLetter.job_key == "document:d-1")))


def test_a_model_job_dead_letter_has_no_crawl(session: Session) -> None:
    assert save(session) is True
    [letter] = letters(session)
    assert (letter.kind, letter.crawl_id, letter.url, letter.attempts) == ("index", None, URL, 4)


def test_a_copy_of_a_job_that_gave_up_adds_no_second_dead_letter(session: Session) -> None:
    assert (save(session), save(session)) == (True, False)
    assert [letter.attempts for letter in letters(session)] == [4]


def test_a_job_sent_back_that_fails_again_updates_its_dead_letter(session: Session) -> None:
    save(session)
    [letter] = letters(session)
    letter.retried_at = datetime.now(UTC)
    session.flush()

    assert save(session, error="HTTP 429") is True  # a new failure, counted again

    [again] = letters(session)
    assert (again.id, again.attempts, again.last_error, again.retried_at) == (
        letter.id,
        8,
        "HTTP 429",
        None,
    )


@pytest.mark.parametrize(
    "fields",
    [
        {"kind": "index", "crawl_id": None, "job_key": None, "url": "u"},  # no job key
        {"kind": "crawl", "crawl_id": None, "job_key": None, "url": "u"},  # no crawl
        {"kind": "mail", "crawl_id": None, "job_key": "k", "url": None},  # unknown kind
    ],
    ids=["model-job-without-key", "crawl-job-without-crawl", "unknown-kind"],
)
def test_a_dead_letter_must_say_which_job_it_is(
    session: Session, fields: dict[str, object]
) -> None:
    session.add(DeadLetter(last_error="x", attempts=1, payload={}, **fields))
    with pytest.raises(IntegrityError, match=r"ck_dead_letters_(job_identity|kind)"):
        session.flush()


# --- running a model job ---

Sent = list[tuple[ModelJob, float]]


def index_job(attempt: int = 0) -> ModelJob:
    return ModelJob(
        task="docs_crawler.index_document",
        kind="index",
        key="document:d-1",
        url=URL,
        args={"document_id": "d-1"},
        attempt=attempt,
    )


@pytest.fixture
def sent() -> Sent:
    return []


@pytest.fixture
def deps(session: Session, sent: Sent) -> ModelJobDeps:
    factory = sessionmaker(bind=session.connection(), join_transaction_mode="create_savepoint")
    return ModelJobDeps(
        session_factory=factory,
        send=lambda job, delay: sent.append((job, delay)),
        retry=RetryPolicy(max_attempts=3, rng=random.Random(1)),
    )


def fails_with(error: Exception) -> Callable[[], None]:
    def work() -> None:
        raise error

    return work


def test_a_job_that_works_is_done(deps: ModelJobDeps, sent: Sent) -> None:
    assert run_model_job(index_job(), deps, lambda: None) is JobOutcome.DONE
    assert sent == []


def test_a_429_is_tried_again_no_sooner_than_retry_after(deps: ModelJobDeps, sent: Sent) -> None:
    error = ModelCallError("HTTP 429", outcome=Outcome.RETRY, status=429, retry_after=7.0)

    assert run_model_job(index_job(), deps, fails_with(error)) is JobOutcome.RETRY

    [(job, delay)] = sent
    assert (job.attempt, job.key) == (1, "document:d-1")
    assert delay >= 7.0


def test_the_rate_limit_sends_the_job_back_without_using_an_attempt(
    deps: ModelJobDeps, sent: Sent
) -> None:
    outcome = run_model_job(index_job(attempt=2), deps, fails_with(ModelRateLimitedError(12.0)))
    assert outcome is JobOutcome.RATE_LIMITED
    assert [(job.attempt, delay) for job, delay in sent] == [(2, 12.0)]


def test_the_last_failed_attempt_becomes_a_dead_letter(
    deps: ModelJobDeps, sent: Sent, session: Session
) -> None:
    error = ModelCallError("HTTP 503", outcome=Outcome.RETRY, status=503)

    outcome = run_model_job(index_job(attempt=2), deps, fails_with(error))

    assert (outcome, sent) == (JobOutcome.DEAD_LETTER, [])
    [letter] = letters(session)
    assert (letter.kind, letter.attempts, letter.last_error) == ("index", 3, "HTTP 503")


def test_a_call_that_cannot_work_is_dead_lettered_at_once(
    deps: ModelJobDeps, sent: Sent, session: Session
) -> None:
    error = ModelNotConfiguredError("QWEN_API_KEY is not set")
    assert run_model_job(index_job(), deps, fails_with(error)) is JobOutcome.DEAD_LETTER
    assert sent == []
    assert [letter.attempts for letter in letters(session)] == [1]


def test_an_unexpected_error_is_dead_lettered_with_its_type(
    deps: ModelJobDeps, session: Session
) -> None:
    assert give_up(index_job(), deps, KeyError("chunks")) is JobOutcome.DEAD_LETTER
    assert [letter.last_error for letter in letters(session)] == ["KeyError: 'chunks'"]


def test_an_admin_sends_a_model_job_back_once_and_a_new_failure_counts_again(
    deps: ModelJobDeps, sent: Sent, session: Session
) -> None:
    give_up(index_job(attempt=2), deps, ValueError("bad"))
    [letter] = letters(session)

    job = retry_model_dead_letter(deps, letter.id)
    with pytest.raises(DeadLetterAlreadyRetriedError):
        retry_model_dead_letter(deps, letter.id)
    give_up(job, deps, ValueError("bad again"))

    assert [(j.task, j.args, j.attempt, delay) for j, delay in sent] == [
        ("docs_crawler.index_document", {"document_id": "d-1"}, 0, 0)
    ]
    [again] = letters(session)
    assert (again.id, again.attempts, again.retried_at) == (letter.id, 4, None)


def test_a_crawl_dead_letter_is_not_sent_to_a_model_queue(
    deps: ModelJobDeps, session: Session
) -> None:
    url = "http://testsite:8000/always-fail"
    crawl_id = create_crawl(session, site="testsite", mode="full", max_pages=1, seeds=[url])
    save_dead_letter(session, crawl_id=crawl_id, url=url, error="x", attempts=1, payload={})
    letter_id = session.scalars(select(DeadLetter.id).where(DeadLetter.crawl_id == crawl_id)).one()

    with pytest.raises(DeadLetterRetryError, match="crawl job"):
        retry_model_dead_letter(deps, letter_id)
