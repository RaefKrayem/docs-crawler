"""Scale the crawl workers on the number of jobs waiting for one (the bonus task).

Runs in its own container (Dockerfile.autoscaler, compose profile "autoscale"): every
AUTOSCALE_INTERVAL_SECONDS it reads the jobs ready in the crawl queues from RabbitMQ's
management API, counts the running workers, and runs `docker compose up --scale worker=N`.

- One worker per AUTOSCALE_JOBS_PER_WORKER ready jobs, between AUTOSCALE_MIN_WORKERS and
  AUTOSCALE_MAX_WORKERS.
- Up at once; down one worker at a time, and only AUTOSCALE_COOLDOWN_SECONDS after the last
  change, so a short dip does not stop workers that are needed again a moment later.
- Only ready jobs count. Jobs waiting for a rate-limit slot or a retry sit with a worker as
  delayed messages; more workers would not make them go faster.

Only the standard library: the container is Docker's CLI image plus Python, without the
app's packages.
"""

import json
import logging
import math
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from base64 import b64encode
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

logger = logging.getLogger("autoscaler")

WORKER_SERVICE = "worker"


class SettingsError(ValueError):
    """An AUTOSCALE_* or RabbitMQ setting is missing or invalid."""


@dataclass(frozen=True)
class AutoscaleSettings:
    min_workers: int
    max_workers: int
    jobs_per_worker: int
    cooldown_seconds: int
    interval_seconds: int
    queues: tuple[str, ...]
    rabbitmq_api_url: str
    rabbitmq_user: str
    rabbitmq_password: str
    project_dir: str  # where the compose project's files are mounted

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "AutoscaleSettings":
        def whole_number(name: str, default: int) -> int:
            raw = env.get(name, "").strip() or str(default)
            if not raw.isdigit() or int(raw) < 1:
                raise SettingsError(f"{name} must be a whole number of at least 1, not {raw!r}")
            return int(raw)

        def required(name: str) -> str:
            value = env.get(name, "")
            if not value:
                raise SettingsError(f"{name} is not set")
            return value

        settings = cls(
            min_workers=whole_number("AUTOSCALE_MIN_WORKERS", 1),
            max_workers=whole_number("AUTOSCALE_MAX_WORKERS", 4),
            jobs_per_worker=whole_number("AUTOSCALE_JOBS_PER_WORKER", 20),
            cooldown_seconds=whole_number("AUTOSCALE_COOLDOWN_SECONDS", 60),
            interval_seconds=whole_number("AUTOSCALE_INTERVAL_SECONDS", 10),
            queues=tuple(
                name.strip()
                for name in env.get("AUTOSCALE_QUEUES", "celery").split(",")
                if name.strip()
            ),
            rabbitmq_api_url=env.get("RABBITMQ_API_URL", "http://rabbitmq:15672").rstrip("/"),
            rabbitmq_user=required("RABBITMQ_USER"),
            rabbitmq_password=required("RABBITMQ_PASSWORD"),
            project_dir=env.get("COMPOSE_PROJECT_DIR", "/project"),
        )
        if settings.min_workers > settings.max_workers:
            raise SettingsError(
                f"AUTOSCALE_MIN_WORKERS ({settings.min_workers}) is above "
                f"AUTOSCALE_MAX_WORKERS ({settings.max_workers})"
            )
        if not settings.queues:
            raise SettingsError("AUTOSCALE_QUEUES names no queue")
        return settings


@dataclass(frozen=True)
class Decision:
    target: int
    reason: str


def decide(
    ready_jobs: int, current: int, seconds_since_change: float, settings: AutoscaleSettings
) -> Decision:
    """How many workers to run next: up at once, down one at a time after the cooldown."""
    wanted = math.ceil(ready_jobs / settings.jobs_per_worker)
    wanted = min(max(wanted, settings.min_workers), settings.max_workers)
    if wanted > current:
        return Decision(wanted, f"up to {wanted}")
    if wanted < current:
        left = settings.cooldown_seconds - seconds_since_change
        if left > 0:
            return Decision(current, f"{wanted} would do; waiting {math.ceil(left)} s more")
        return Decision(current - 1, f"down one, towards {wanted}")
    return Decision(current, "steady")


def ready_jobs(queues: object, names: Iterable[str]) -> int:
    """Jobs ready in the named queues, from the management API's /api/queues answer.

    A queue that does not exist yet has no jobs.
    """
    if not isinstance(queues, list):
        raise ValueError(f"expected a list of queues, got {type(queues).__name__}")
    wanted = set(names)
    total = 0
    for queue in queues:
        if isinstance(queue, dict) and queue.get("name") in wanted:
            ready = queue.get("messages_ready", 0)
            total += ready if isinstance(ready, int) else 0
    return total


# --- talking to RabbitMQ and Docker: checked by running it ---


def fetch_queues(settings: AutoscaleSettings) -> object:
    credentials = f"{settings.rabbitmq_user}:{settings.rabbitmq_password}".encode()
    request = urllib.request.Request(
        f"{settings.rabbitmq_api_url}/api/queues/%2F?columns=name,messages_ready",
        headers={"Authorization": "Basic " + b64encode(credentials).decode()},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        answer: object = json.load(response)
        return answer


def docker(*args: str) -> str:
    done = subprocess.run(["docker", *args], capture_output=True, text=True, check=True)
    return done.stdout


def own_project() -> str:
    """The compose project this container belongs to, so it scales its own stack."""
    label = '{{index .Config.Labels "com.docker.compose.project"}}'
    project = docker("inspect", "--format", label, os.environ["HOSTNAME"]).strip()
    if not project:
        raise RuntimeError("this container was not started by docker compose")
    return project


def running_workers(project: str) -> int:
    ids = docker(
        "ps", "--quiet", "--filter", "status=running",
        "--filter", f"label=com.docker.compose.project={project}",
        "--filter", f"label=com.docker.compose.service={WORKER_SERVICE}",
    )  # fmt: skip
    return len(ids.split())


def scale_workers(project: str, count: int, settings: AutoscaleSettings) -> None:
    docker(
        "compose", "--project-name", project,
        "--project-directory", settings.project_dir,
        "--file", f"{settings.project_dir}/docker-compose.yml",
        "up", "--detach", "--no-deps", "--no-recreate", "--no-build",
        "--scale", f"{WORKER_SERVICE}={count}", WORKER_SERVICE,
    )  # fmt: skip


def run(settings: AutoscaleSettings, project: str) -> None:
    last_change = time.monotonic() - settings.cooldown_seconds  # free to act at once
    while True:
        try:
            ready = ready_jobs(fetch_queues(settings), settings.queues)
        except (OSError, ValueError) as error:  # URLError is an OSError; bad JSON a ValueError
            logger.warning("cannot read the queues from RabbitMQ (%s); trying again", error)
            time.sleep(settings.interval_seconds)
            continue
        current = running_workers(project)
        decision = decide(ready, current, time.monotonic() - last_change, settings)
        logger.info(
            "ready=%d workers=%d target=%d (%s)", ready, current, decision.target, decision.reason
        )
        if decision.target != current:
            try:
                scale_workers(project, decision.target, settings)
                last_change = time.monotonic()
            except subprocess.CalledProcessError as error:
                logger.error("scaling to %d failed: %s", decision.target, error.stderr.strip())
        time.sleep(settings.interval_seconds)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        settings = AutoscaleSettings.from_env(os.environ)
    except SettingsError as error:
        sys.exit(f"autoscaler: {error}")
    project = own_project()
    logger.info(
        "scaling %s/%s between %d and %d workers, one per %d ready jobs in %s",
        project, WORKER_SERVICE, settings.min_workers, settings.max_workers,
        settings.jobs_per_worker, ", ".join(settings.queues),
    )  # fmt: skip
    run(settings, project)


if __name__ == "__main__":
    main()
