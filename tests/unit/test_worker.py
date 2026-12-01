import json
import os
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from celery.signals import celeryd_init

from docs_crawler.config import SettingsError
from docs_crawler.crawler.pipeline import CrawlJob, Outcome, PageResult, PipelineDeps
from docs_crawler.worker import app as app_module
from docs_crawler.worker import tasks
from docs_crawler.worker.app import app, use_broker_from_settings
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


def test_send_job_passes_a_delay_as_countdown(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(crawl_page_task, "apply_async", lambda **options: sent.append(options))

    send_job(JOB, 2.5)

    assert sent == [{"kwargs": asdict(JOB), "countdown": 2.5}]


# --- where the broker comes from ---

SETTING_NAMES = ("DATABASE_URL", "REDIS_URL", "BROKER_URL", "CRAWLER_USER_AGENT", "TESTSITE_URL")
BROKER = "amqp://crawler:secret@rabbitmq:5672//"


def test_the_app_works_without_any_settings(tmp_path: Path) -> None:
    """Like CI's unit test job: no .env, no settings. Run apart, so nothing is cached."""
    code = """
from docs_crawler.worker.app import app
from docs_crawler.worker.tasks import crawl_page_task
assert app.conf.task_acks_late is True
assert app.conf.task_acks_late is True  # read twice: the first read must not break it
assert app.conf.broker_url is None  # set only when a worker starts or a job is sent
try:
    crawl_page_task(crawl_id=1, site="nowhere", url="u", depth=0, max_pages=1)
except ValueError as error:
    assert "unknown site" in str(error), error
else:
    raise AssertionError("the task accepted an unknown site")
"""
    env = {name: value for name, value in os.environ.items() if name not in SETTING_NAMES}
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


def test_the_broker_comes_from_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(app.conf, "broker_url", None)
    monkeypatch.setattr(app_module, "get_settings", lambda: SimpleNamespace(broker_url=BROKER))

    use_broker_from_settings()

    assert app.conf.broker_url == BROKER


def test_a_worker_takes_the_broker_from_the_settings_when_it_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(app.conf, "broker_url", None)
    monkeypatch.setattr(app_module, "get_settings", lambda: SimpleNamespace(broker_url=BROKER))

    celeryd_init.send(sender="worker@test", instance=None, conf=app.conf, options={})

    assert app.conf.broker_url == BROKER


def test_invalid_settings_stop_the_worker_with_the_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    def invalid() -> SimpleNamespace:
        raise SettingsError("Invalid settings (BROKER_URL: Field required).")

    monkeypatch.setattr(app_module, "get_settings", invalid)
    # Celery's signal swallows an Exception from a handler, but not SystemExit.
    with pytest.raises(SystemExit, match=r"cannot start.*BROKER_URL"):
        celeryd_init.send(sender="worker@test", instance=None, conf=app.conf, options={})


def test_a_job_is_retried_while_the_database_or_redis_is_down() -> None:
    from redis.exceptions import ConnectionError as RedisConnectionError
    from sqlalchemy.exc import OperationalError

    task: Any = crawl_page_task  # celery-types does not declare the retry options
    assert {OperationalError, RedisConnectionError} <= set(task.autoretry_for)
    assert task.max_retries is None  # as long as the outage lasts
    assert task.retry_backoff is True
    assert task.retry_jitter is True


def test_the_task_passes_the_attempt_on(monkeypatch: pytest.MonkeyPatch) -> None:
    received: list[CrawlJob] = []

    def fake_crawl_page(job: CrawlJob, deps: PipelineDeps) -> PageResult:
        received.append(job)
        return PageResult(Outcome.RETRY)

    monkeypatch.setattr(tasks, "crawl_page", fake_crawl_page)
    monkeypatch.setattr(tasks, "worker_deps", lambda: object())

    crawl_page_task(**(asdict(JOB) | {"attempt": 2}))

    assert received[0].attempt == 2


def test_an_unexpected_error_becomes_a_dead_letter_instead_of_a_lost_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    given_up: list[tuple[CrawlJob, Exception]] = []

    def broken(job: CrawlJob, deps: PipelineDeps) -> PageResult:
        raise KeyError("a bug")

    def fake_give_up(job: CrawlJob, deps: PipelineDeps, error: Exception) -> PageResult:
        given_up.append((job, error))
        return PageResult(Outcome.DEAD_LETTER)

    monkeypatch.setattr(tasks, "crawl_page", broken)
    monkeypatch.setattr(tasks, "give_up", fake_give_up)
    monkeypatch.setattr(tasks, "worker_deps", lambda: object())

    assert crawl_page_task(**asdict(JOB)) == "dead-letter"
    [(job, error)] = given_up
    assert (job, type(error)) == (JOB, KeyError)


def test_a_database_outage_still_goes_to_celery_to_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy.exc import OperationalError

    def database_down(job: CrawlJob, deps: PipelineDeps) -> PageResult:
        raise OperationalError("SELECT 1", {}, ConnectionError("down"))

    monkeypatch.setattr(tasks, "crawl_page", database_down)
    monkeypatch.setattr(tasks, "give_up", lambda *_: pytest.fail("must not give up"))
    monkeypatch.setattr(tasks, "worker_deps", lambda: object())

    with pytest.raises(OperationalError):
        crawl_page_task.run(**asdict(JOB))  # run(): the function itself, without Celery's retry
