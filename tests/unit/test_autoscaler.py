import ast
import sys
from pathlib import Path

import pytest

from docs_crawler import autoscaler
from docs_crawler.autoscaler import AutoscaleSettings, SettingsError, decide, ready_jobs

CREDENTIALS = {"RABBITMQ_USER": "crawler", "RABBITMQ_PASSWORD": "secret"}
SETTINGS = AutoscaleSettings.from_env(CREDENTIALS)  # min 1, max 4, 20 jobs each, 60 s


# --- settings ---


def test_defaults() -> None:
    assert (SETTINGS.min_workers, SETTINGS.max_workers, SETTINGS.jobs_per_worker) == (1, 4, 20)
    assert (SETTINGS.cooldown_seconds, SETTINGS.interval_seconds) == (60, 10)
    assert SETTINGS.queues == ("celery",)


def test_settings_come_from_the_environment() -> None:
    settings = AutoscaleSettings.from_env(
        {
            **CREDENTIALS,
            "AUTOSCALE_MAX_WORKERS": "8",
            "AUTOSCALE_QUEUES": "crawl.mdn, crawl.devdocs",
        }
    )
    assert settings.max_workers == 8
    assert settings.queues == ("crawl.mdn", "crawl.devdocs")


@pytest.mark.parametrize("value", ["0", "-2", "two", "1.5"])
def test_a_bad_number_is_refused_with_its_name(value: str) -> None:
    with pytest.raises(SettingsError, match="AUTOSCALE_JOBS_PER_WORKER"):
        AutoscaleSettings.from_env({**CREDENTIALS, "AUTOSCALE_JOBS_PER_WORKER": value})


def test_min_above_max_is_refused() -> None:
    with pytest.raises(SettingsError, match="above"):
        AutoscaleSettings.from_env({**CREDENTIALS, "AUTOSCALE_MIN_WORKERS": "5"})


def test_the_rabbitmq_login_is_required() -> None:
    with pytest.raises(SettingsError, match="RABBITMQ_PASSWORD"):
        AutoscaleSettings.from_env({"RABBITMQ_USER": "crawler"})


# --- the scaling rule ---


def test_an_empty_queue_keeps_the_minimum() -> None:
    assert decide(0, 1, 999, SETTINGS).target == 1


def test_a_big_queue_scales_up_at_once_but_not_past_the_maximum() -> None:
    assert decide(500, 1, 0, SETTINGS).target == 4  # even right after a change


def test_one_worker_per_twenty_ready_jobs() -> None:
    targets = [decide(jobs, 1, 999, SETTINGS).target for jobs in (1, 20, 21, 41, 61)]
    assert targets == [1, 1, 2, 3, 4]


def test_a_dip_inside_the_cooldown_changes_nothing() -> None:
    decision = decide(0, 4, 30, SETTINGS)
    assert decision.target == 4
    assert "30 s more" in decision.reason


def test_after_the_cooldown_it_goes_down_one_worker_at_a_time() -> None:
    assert decide(0, 4, 60, SETTINGS).target == 3


def test_steady_when_the_count_is_right() -> None:
    assert decide(45, 3, 999, SETTINGS) == autoscaler.Decision(3, "steady")


# --- reading the queues ---


def test_only_the_named_queues_count() -> None:
    queues = [
        {"name": "celery", "messages_ready": 37},
        {"name": "celery@abc.celery.pidbox", "messages_ready": 5},  # Celery's own
        {"name": "celeryev.123", "messages_ready": 9},
    ]
    assert ready_jobs(queues, ["celery"]) == 37


def test_queues_are_summed_and_a_missing_one_counts_zero() -> None:
    queues = [
        {"name": "crawl.mdn", "messages_ready": 3},
        {"name": "crawl.devdocs", "messages_ready": 4},
    ]
    assert ready_jobs(queues, ["crawl.mdn", "crawl.devdocs", "crawl.testsite"]) == 7


def test_an_answer_that_is_not_a_list_is_an_error() -> None:
    with pytest.raises(ValueError, match="list of queues"):
        ready_jobs({"error": "not_authorised"}, ["celery"])


def test_it_imports_only_the_standard_library() -> None:
    """The container has Python but none of the app's packages."""
    tree = ast.parse(Path(autoscaler.__file__).read_text(encoding="utf-8"))
    imported = {
        alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        node.module.split(".")[0] for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
    }  # fmt: skip
    assert imported <= sys.stdlib_module_names
