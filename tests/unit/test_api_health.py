from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient

from docs_crawler.api.app import create_app
from docs_crawler.api.deps import get_health_probe
from docs_crawler.api.routes.health import summarize
from docs_crawler.api.settings import ApiSettings

SETTINGS = ApiSettings(
    jwt_secret="s" * 32,
    admin_username="admin",
    admin_password="admin-password-1",
    viewer_username="viewer",
    viewer_password="viewer-password-1",
)


@dataclass
class FakeProbe:
    db: bool = True
    cache: bool = True
    queue: int | None = 3
    workers: int = 2
    model_jobs: int = 5  # waiting in each model queue

    def database(self) -> bool:
        return self.db

    def redis(self) -> bool:
        return self.cache

    def queue_length(self, queue: str) -> int | None:
        if self.queue is None:  # RabbitMQ down: no queue can be read
            return None
        return self.queue if queue == "celery" else self.model_jobs

    def active_workers(self) -> int:
        return self.workers


def get(probe: FakeProbe) -> tuple[int, dict[str, object]]:
    app = create_app(SETTINGS)  # not started: no real connections
    app.dependency_overrides[get_health_probe] = lambda: probe
    answer = TestClient(app).get("/api/health")
    return answer.status_code, answer.json()


def test_everything_up_is_ok_with_the_numbers() -> None:
    assert get(FakeProbe()) == (
        200,
        {
            "status": "ok",
            "database": True,
            "redis": True,
            "rabbitmq": True,
            "queue_length": 3,
            "active_workers": 2,
            "model_queues": {"index": 5, "extract": 5, "ask": 5},
        },
    )


def test_no_worker_running_is_degraded_but_still_200() -> None:
    status, body = get(FakeProbe(workers=0))
    assert (status, body["status"]) == (200, "degraded")


@pytest.mark.parametrize(
    "probe",
    [FakeProbe(db=False), FakeProbe(cache=False), FakeProbe(queue=None)],
    ids=["database-down", "redis-down", "rabbitmq-down"],
)
def test_a_service_down_is_503(probe: FakeProbe) -> None:
    status, body = get(probe)
    assert (status, body["status"]) == (503, "down")


def test_rabbitmq_is_up_exactly_when_the_queue_could_be_read() -> None:
    assert summarize(True, True, 0, 1, {}).rabbitmq is True
    assert summarize(True, True, None, 1, {}).rabbitmq is False


def test_health_needs_no_login_and_the_docs_list_it() -> None:
    spec = TestClient(create_app(SETTINGS)).get("/api/openapi.json").json()
    assert "/api/health" in spec["paths"]
    assert "/api/auth/login" in spec["paths"]


def test_waiting_model_jobs_never_change_the_status() -> None:
    status, body = get(FakeProbe(model_jobs=10_000))
    assert (status, body["status"]) == (200, "ok")
    assert body["model_queues"] == {"index": 10_000, "extract": 10_000, "ask": 10_000}
