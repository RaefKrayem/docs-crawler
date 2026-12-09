"""Model jobs share the dead-letter queue with crawl jobs, known by their job key."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from docs_crawler.db.models import DeadLetter
from docs_crawler.db.repository import save_model_dead_letter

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
