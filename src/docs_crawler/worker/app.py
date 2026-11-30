"""The Celery app: worker containers take crawl jobs from RabbitMQ.

Start a worker with `celery -A docs_crawler.worker.app worker --loglevel=INFO`.

The settings below make a job survive its worker dying (R34, R36): the message is acked
only after the job ends, so RabbitMQ gives an unfinished job to another worker.
"""

import logging

from celery import Celery

from docs_crawler.config import get_settings

# httpx2 logs every request at INFO; the pipeline already logs one line per page with its
# status, so the worker log stays one line per page.
logging.getLogger("httpx2").setLevel(logging.WARNING)

app = Celery("docs_crawler", include=["docs_crawler.worker.tasks"])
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
# Read when Celery first needs it, not at import, so importing this module (in tests,
# or to send a job) does not require every setting to be present yet.
app.add_defaults(lambda: {"broker_url": get_settings().broker_url})
