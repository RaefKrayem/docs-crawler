"""Running a model job (index, extract, ask) with the Phase 1 failure rules.

A model call that fails for now (429, 5xx, timeout, refused connection) is tried again
after an exponential backoff with jitter, never sooner than the provider's Retry-After.
A call that cannot work (bad output, no API key), or a job out of attempts, becomes a
dead letter an admin can send back. A job the shared rate limit holds back goes back to
the queue without using an attempt. Jobs must be safe to run twice: a worker that dies
mid-job leaves its message to another worker.
"""

import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import TypeAdapter, ValidationError
from sqlalchemy.orm import Session, sessionmaker

from docs_crawler.crawler import retry
from docs_crawler.crawler.pipeline import (
    DeadLetterAlreadyRetriedError,
    DeadLetterNotFoundError,
    DeadLetterRetryError,
    RetryPolicy,
)
from docs_crawler.db.models import ModelJobKind
from docs_crawler.db.repository import get_dead_letter_for_update, save_model_dead_letter
from docs_crawler.llm.errors import ModelCallError, ModelRateLimitedError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModelJob:
    """One message on a model queue.

    `task` is the Celery task that runs it and `kind` its queue. `key` names what the job
    works on ("document:<id>"): a job that keeps failing has one dead letter per key.
    `args` are the task's own arguments; `url` is the page it is about, for admins.
    """

    task: str
    kind: ModelJobKind
    key: str
    url: str | None
    args: dict[str, str | int]
    attempt: int = 0


SendModelJob = Callable[[ModelJob, float], None]  # the job, and the delay in seconds


@dataclass(frozen=True)
class ModelJobDeps:
    session_factory: sessionmaker[Session]
    send: SendModelJob
    retry: RetryPolicy = field(default_factory=RetryPolicy)


class JobOutcome(StrEnum):
    DONE = "done"
    RETRY = "retry"  # sent back after a backoff, one attempt used
    RATE_LIMITED = "rate_limited"  # sent back for later, no attempt used
    DEAD_LETTER = "dead_letter"


_JOB = TypeAdapter(ModelJob)


def run_model_job(job: ModelJob, deps: ModelJobDeps, work: Callable[[], object]) -> JobOutcome:
    """Run `work` for the job and handle a failed model call by the rules above.

    Other errors are not caught: the task boundary decides (see `give_up`).
    """
    try:
        work()
    except ModelRateLimitedError as error:
        deps.send(job, error.wait_seconds)
        logger.info("%s %s: rate limited, again in %.1f s", job.kind, job.key, error.wait_seconds)
        return JobOutcome.RATE_LIMITED
    except ModelCallError as error:
        if error.outcome is retry.Outcome.RETRY:
            return _retry_later(job, deps, str(error), error.retry_after)
        return _dead_letter(job, deps, str(error), attempts=job.attempt + 1)
    return JobOutcome.DONE


def give_up(job: ModelJob, deps: ModelJobDeps, error: Exception) -> JobOutcome:
    """Dead-letter a job that failed with an unexpected error (a bug, bad data)."""
    reason = f"{type(error).__name__}: {error}"
    return _dead_letter(job, deps, reason, attempts=job.attempt + 1)


def retry_model_dead_letter(deps: ModelJobDeps, dead_letter_id: int) -> ModelJob:
    """Send a model job's dead letter back to its queue for a fresh set of attempts."""
    with deps.session_factory.begin() as session:
        letter = get_dead_letter_for_update(session, dead_letter_id)
        if letter is None:
            raise DeadLetterNotFoundError(f"there is no dead letter {dead_letter_id}")
        if letter.kind == "crawl":
            raise DeadLetterRetryError(f"dead letter {dead_letter_id} is a crawl job")
        if letter.retried_at is not None:
            raise DeadLetterAlreadyRetriedError(
                f"dead letter {dead_letter_id} was already sent back at {letter.retried_at}"
            )
        try:
            job = replace(_JOB.validate_python(letter.payload), attempt=0)
        except ValidationError as error:
            raise DeadLetterRetryError(f"dead letter {dead_letter_id}: bad job: {error}") from error
        letter.retried_at = datetime.now(UTC)
    deps.send(job, 0)
    logger.info("%s %s sent back from dead letter %s", job.kind, job.key, dead_letter_id)
    return job


def _retry_later(
    job: ModelJob, deps: ModelJobDeps, reason: str, retry_after: float | None
) -> JobOutcome:
    policy = deps.retry
    attempts = job.attempt + 1
    if retry_after is not None and retry_after > policy.max_retry_after_seconds:
        too_long = f"Retry-After {retry_after:.0f} s is over {policy.max_retry_after_seconds:.0f} s"
        return _dead_letter(job, deps, f"{reason}; {too_long}", attempts=attempts)
    if retry.should_dead_letter(attempts, policy.max_attempts):
        return _dead_letter(job, deps, reason, attempts=attempts)
    delay = retry.next_delay(
        attempts, retry_after, base=policy.base_seconds, cap=policy.cap_seconds, rng=policy.rng
    )
    deps.send(replace(job, attempt=attempts), delay)
    logger.warning(
        "%s %s %s: attempt %s of %s failed, trying again in %.1f s",
        job.kind,
        job.key,
        reason,
        attempts,
        policy.max_attempts,
        delay,
    )
    return JobOutcome.RETRY


def _dead_letter(job: ModelJob, deps: ModelJobDeps, reason: str, *, attempts: int) -> JobOutcome:
    with deps.session_factory.begin() as session:
        save_model_dead_letter(
            session,
            kind=job.kind,
            job_key=job.key,
            url=job.url,
            error=reason,
            attempts=attempts,
            payload=asdict(job),
        )
    logger.error("%s %s gave up after %s attempts: %s", job.kind, job.key, attempts, reason)
    return JobOutcome.DEAD_LETTER
