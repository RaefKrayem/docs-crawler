"""GET /health: public, for people and monitors to see whether the crawler can work."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel

from docs_crawler.api.deps import get_health_probe
from docs_crawler.api.health_probe import HealthProbe

router = APIRouter(tags=["health"])


class Health(BaseModel):
    status: Literal["ok", "degraded", "down"]
    database: bool
    redis: bool
    rabbitmq: bool
    queue_length: int | None  # jobs waiting; None when RabbitMQ is down
    active_workers: int


def summarize(database: bool, redis: bool, queue_length: int | None, workers: int) -> Health:
    """down: a service the crawler needs is unreachable; degraded: no worker is running."""
    rabbitmq = queue_length is not None
    if not (database and redis and rabbitmq):
        status: Literal["ok", "degraded", "down"] = "down"
    elif workers == 0:
        status = "degraded"
    else:
        status = "ok"
    return Health(
        status=status,
        database=database,
        redis=redis,
        rabbitmq=rabbitmq,
        queue_length=queue_length,
        active_workers=workers,
    )


@router.get(
    "/health",
    summary="Whether the crawler can work (no login needed)",
    responses={503: {"model": Health, "description": "A service the crawler needs is down"}},
)
def health(response: Response, probe: Annotated[HealthProbe, Depends(get_health_probe)]) -> Health:
    report = summarize(
        probe.database(), probe.redis(), probe.queue_length(), probe.active_workers()
    )
    if report.status == "down":
        response.status_code = 503
    return report
