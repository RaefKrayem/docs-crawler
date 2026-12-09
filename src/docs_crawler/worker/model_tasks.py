"""Sending Phase 2 model jobs to their queues (index, extract, ask)."""

from docs_crawler.llm.jobs import ModelJob
from docs_crawler.worker.app import app


def send_model_job(job: ModelJob, delay_seconds: float = 0) -> None:
    """Queue the job's task on the job kind's queue, after `delay_seconds`.

    Sent by task name, so the API can queue jobs without importing the model tasks.
    """
    kwargs = {**job.args, "attempt": job.attempt}
    if delay_seconds > 0:
        app.send_task(job.task, kwargs=kwargs, queue=job.kind, countdown=delay_seconds)
    else:  # no countdown at all: a countdown of 0 would still mark it as a delayed job
        app.send_task(job.task, kwargs=kwargs, queue=job.kind)
