# docs-crawler

Distributed, fault-tolerant documentation crawler (ForwardMena Phase 1).

**Status:** in progress

## Prerequisites

- Git
- uv
- Docker Desktop

## Run locally

The crawler needs Postgres (with pgvector), Redis and RabbitMQ. Docker Compose starts all
three; every setting comes from a `.env` file that git ignores.

1. Create your settings file and replace every `change-me` with a real password, and the
   `mailto:` address in `CRAWLER_USER_AGENT` with your own contact address:

   ```
   cp .env.example .env
   ```

   Use the same Postgres password in `POSTGRES_PASSWORD` and `DATABASE_URL`. If port 5432
   is already used on your machine (for example by a local Postgres), set `POSTGRES_PORT=5433`
   and change the port in `DATABASE_URL` to match.

2. Start the services and wait until all three show `healthy`:

   ```
   docker compose up -d
   docker compose ps
   ```

| Service  | Address                                   | Login                                  |
|----------|-------------------------------------------|----------------------------------------|
| Postgres | `127.0.0.1:${POSTGRES_PORT}`              | `POSTGRES_USER` / `POSTGRES_PASSWORD`  |
| Redis    | `127.0.0.1:${REDIS_PORT}`                 | `REDIS_PASSWORD`                       |
| RabbitMQ | `127.0.0.1:${RABBITMQ_PORT}`, web UI on `127.0.0.1:${RABBITMQ_UI_PORT}` | `RABBITMQ_USER` / `RABBITMQ_PASSWORD` |

The ports are published on IPv4 only. Use `127.0.0.1` rather than `localhost`: on Windows,
`localhost` tries IPv6 first and each connection stalls until it times out.

3. Stop them with `docker compose down`. The data stays in Docker volumes; add `-v`
   (`docker compose down -v`) to delete it too.

## Run checks locally

```
uv sync
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

`uv run pytest` runs the unit tests only. The integration tests need the services from
"Run locally" and an up-to-date schema; each test rolls back, so they leave no data behind:

```
uv run alembic upgrade head
uv run pytest -m integration
```
