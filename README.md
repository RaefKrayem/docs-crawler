# docs-crawler

Distributed, fault-tolerant documentation crawler (ForwardMena Phase 1).

**Status:** in progress

## Prerequisites

- Git
- uv
- Docker Desktop

## Run locally

Docker Compose starts the whole crawler: Postgres (with pgvector), Redis, RabbitMQ, a local
test site, and the crawl workers. Every setting comes from a `.env` file that git ignores.

1. Create your settings file and replace every `change-me` with a real password, and the
   `mailto:` address in `CRAWLER_USER_AGENT` with your own contact address:

   ```
   cp .env.example .env
   ```

   Use the same passwords in the `*_URL` lines as above them. If port 5432 is already used
   on your machine (for example by a local Postgres), set `POSTGRES_PORT=5433` and change
   the port in `DATABASE_URL` to match.

2. Build and start everything:

   ```
   docker compose up -d --build
   docker compose ps -a
   ```

   `postgres`, `redis`, `rabbitmq` and `testsite` show `healthy`, `worker` shows `Up`, and
   `migrate` shows `Exited (0)`: it brought the database schema up to date and stopped.

| Service  | Address                                   | Login                                  |
|----------|-------------------------------------------|----------------------------------------|
| Postgres | `127.0.0.1:${POSTGRES_PORT}`              | `POSTGRES_USER` / `POSTGRES_PASSWORD`  |
| Redis    | `127.0.0.1:${REDIS_PORT}`                 | `REDIS_PASSWORD`                       |
| RabbitMQ | `127.0.0.1:${RABBITMQ_PORT}`, web UI on `127.0.0.1:${RABBITMQ_UI_PORT}` | `RABBITMQ_USER` / `RABBITMQ_PASSWORD` |
| Test site | `http://127.0.0.1:${TESTSITE_PORT}/docs/1` | none                                  |

The ports are published on IPv4 only. Use `127.0.0.1` rather than `localhost`: on Windows,
`localhost` tries IPv6 first and each connection stalls until it times out.

3. Stop everything with `docker compose down`. The data stays in Docker volumes; add `-v`
   (`docker compose down -v`) to delete it too.

## Crawl

Start a crawl from inside a worker container, where the test site has the same address
(`http://testsite:8000`) as for every worker:

```
docker compose exec worker python -m docs_crawler.start_crawl testsite
docker compose exec worker python -m docs_crawler.start_crawl testsite --max-pages 50
```

It prints the crawl id. Only the local test site can be crawled for now: robots.txt checks
and the shared rate limit come before any real site.

Watch it work:

- `docker compose logs -f worker`: one line per page, e.g.
  `crawl=7 url=http://testsite:8000/docs/12 status=200 result=saved links=3 queued=2 remaining=41`
- the RabbitMQ web UI, queue `celery`: jobs waiting and in progress
- the `crawls` table: `status` becomes `finished`, with the queued, fetched and failed counts

## Scale the workers

Each worker is its own container. Workers share only the queue (RabbitMQ), the database
and Redis, so you can run as many as you like:

```
docker compose up -d --scale worker=4
```

Pass `--scale` every time: a plain `docker compose up -d` goes back to one worker. A shared
"seen" set in Redis makes sure each URL is queued only once, whatever the number of
workers. To check that no page was fetched twice in crawl 7 (the answer is no rows):

```sql
SELECT page_id FROM fetches WHERE crawl_id = 7 GROUP BY page_id HAVING count(*) > 1;
```

## Crash demo: kill a worker mid-crawl

A worker confirms a job to RabbitMQ only after finishing it, so the job of a worker that
dies is given to another worker. Slow pages make this easy to see:

1. Set `TESTSITE_LATENCY_MS=3000` in `.env` (each test page then takes 3 seconds), then:

   ```
   docker compose up -d --scale worker=4
   docker compose exec worker python -m docs_crawler.start_crawl testsite --max-pages 40
   docker compose logs -f worker
   ```

2. When a worker logs `Task docs_crawler.crawl_page[<id>] received`, kill it:

   ```
   docker kill docs-crawler-worker-2
   ```

3. The same task id appears at once in another worker's log, `received` then `succeeded`.
   The crawl still finishes with 40 pages, and the query above still returns no rows.
   Set `TESTSITE_LATENCY_MS` back to `0` and run `docker compose up -d` afterwards.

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
