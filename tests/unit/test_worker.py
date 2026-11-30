import json
from dataclasses import asdict
from typing import Any

import pytest

from docs_crawler.crawler.pipeline import CrawlJob, Outcome, PageResult, PipelineDeps
from docs_crawler.worker import tasks
from docs_crawler.worker.app import app
from docs_crawler.worker.tasks import TASK_NAME, crawl_page_task, send_job

JOB = CrawlJob(
    crawl_id=7, site="testsite", url="http://testsite:8000/docs/1", depth=0, max_pages=50
)


def test_a_job_survives_its_worker_dying() -> None:
    assert app.conf.task_acks_late is True
    assert app.conf.task_reject_on_worker_lost is True
    assert app.conf.worker_prefetch_multiplier == 1


def test_jobs_travel_as_json_only() -> None:
    assert app.conf.task_serializer == "json"
    assert app.conf.accept_content == ["json"]
    json.dumps(asdict(JOB))  # every CrawlJob field is JSON-safe


def test_the_task_is_registered_under_a_stable_name() -> None:
    # Workers look tasks up by this name, so renaming the function must not change it.
    assert crawl_page_task.name == TASK_NAME
    assert TASK_NAME in app.tasks


def test_the_task_runs_the_pipeline_with_the_job_from_its_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    received: list[CrawlJob] = []
    deps = object()

    def fake_crawl_page(job: CrawlJob, given_deps: PipelineDeps) -> PageResult:
        assert given_deps is deps
        received.append(job)
        return PageResult(Outcome.SAVED)

    monkeypatch.setattr(tasks, "crawl_page", fake_crawl_page)
    monkeypatch.setattr(tasks, "worker_deps", lambda: deps)

    assert crawl_page_task(**asdict(JOB)) == "saved"
    assert received == [JOB]


def test_a_job_for_an_unknown_site_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tasks, "worker_deps", lambda: pytest.fail("must not get this far"))
    with pytest.raises(ValueError, match="unknown site 'nowhere'"):
        crawl_page_task(**(asdict(JOB) | {"site": "nowhere"}))


def test_send_job_queues_the_job_as_keyword_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(crawl_page_task, "apply_async", lambda **options: sent.append(options))

    send_job(JOB)

    assert sent == [{"kwargs": asdict(JOB)}]
