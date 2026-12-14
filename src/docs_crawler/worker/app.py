"""The Celery app: worker containers take crawl jobs from RabbitMQ.

Start a worker with `celery -A docs_crawler.worker.app worker --loglevel=INFO`.

The settings below make a job survive its worker dying (R34, R36): the message is acked
only after the job ends, so RabbitMQ gives an unfinished job to another worker.
"""

import logging
from typing import Final

from celery import Celery
from celery.signals import celeryd_init

from docs_crawler.config import SettingsError, get_settings
from docs_crawler.db.models import MODEL_JOB_KINDS
from docs_crawler.llm.jobs import ModelJob
from docs_crawler.rag.query_embedding import EMBED_QUERY_TASK, QUERY_QUEUE

# httpx2 logs every request at INFO; the pipeline already logs one line per page with its
# status, so the worker log stays one line per page.
logging.getLogger("httpx2").setLevel(logging.WARNING)

app = Celery(
    "docs_crawler", include=["docs_crawler.worker.tasks", "docs_crawler.worker.model_tasks"]
)
# Phase 2 model jobs wait in their own queues, which only the model-worker service reads,
# so slow model calls never hold up crawl jobs (those stay in Celery's default queue).
MODEL_QUEUES: Final = MODEL_JOB_KINDS
app.conf.update(
    # Ack after the job, not before: a job whose worker dies goes back to the queue.
    task_acks_late=True,
    # Also when only the child process dies (killed, out of memory), not the whole worker.
    task_reject_on_worker_lost=True,
    # A worker holds one job at a time, so a dead worker strands at most one, and an
    # idle worker never waits behind jobs another worker took in advance.
    worker_prefetch_multiplier=1,
    # Jobs carry plain JSON (see CrawlJob), never pickled Python objects.
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_ignore_result=True,  # results are in Postgres; nothing reads Celery's
    broker_connection_retry_on_startup=True,  # RabbitMQ may still be starting
)


def use_broker_from_settings() -> None:
    """Point the app at BROKER_URL; raises SettingsError if the settings are invalid.

    Called where a broker is really needed (a worker starting, a command sending jobs),
    not at import, so the app's modules import and test without any settings. It must
    not be a lazy Celery config value either: if reading the settings fails while Celery
    loads its config, Celery is left half-configured and later falls back to a default
    broker instead of failing.
    """
    app.conf.update(broker_url=get_settings().broker_url)


def send_model_job(job: ModelJob, delay_seconds: float = 0) -> None:
    """Queue the job's task on the job kind's queue, after `delay_seconds`.

    Sent by task name, so the API can queue jobs without importing the model tasks.
    """
    kwargs = {**job.args, "attempt": job.attempt}
    if delay_seconds > 0:
        app.send_task(job.task, kwargs=kwargs, queue=job.kind, countdown=delay_seconds)
    else:  # no countdown at all: a countdown of 0 would still mark it as a delayed job
        app.send_task(job.task, kwargs=kwargs, queue=job.kind)


def send_query_job(question: str, reply_to: str, expires_seconds: float) -> None:
    """Queue a search question to be embedded (rag/query_embedding.py).

    It expires when the search stops waiting: a worker drops it unrun if it waited longer.
    """
    kwargs = {"question": question, "reply_to": reply_to}
    app.send_task(EMBED_QUERY_TASK, kwargs=kwargs, queue=QUERY_QUEUE, expires=expires_seconds)


@celeryd_init.connect
def _configure_worker(**_: object) -> None:
    """Runs when a worker starts, before it connects to the broker.

    Celery catches and only logs an Exception raised by a signal handler, and the worker
    would then start with its default broker (guest@localhost). SystemExit is not an
    Exception, so it stops the worker, with the reason as the last line of its output.
    """
    try:
        use_broker_from_settings()
    except SettingsError as error:
        raise SystemExit(f"The worker cannot start: {error}") from error
