# docs-crawler

Distributed, fault-tolerant documentation crawler that answers questions about the
crawled pages with citations (ForwardMena Phases 1 and 2).

The report covers both phases: the sites, architecture, data model, technology choices,
fault tolerance, the scaling benchmark and compliance, then chunking, models and cost, the
knowledge graph and the evaluation: [`docs/report.pdf`](docs/report.pdf).

**Version:** 2.0.0. What changed in each version, and how to upgrade, is in
[`CHANGELOG.md`](CHANGELOG.md); each version is a
[release](https://github.com/RaefKrayem/docs-crawler/releases) with a `vX.Y.Z` tag.

## Phase 2: Track 1 (GraphRAG)

Declared on 2026-12-08. Phase 2 answers questions about the crawled docs, with citations to
the source pages, in two modes:

- **RAG**: hybrid search over chunks of the pages (keyword search + vector search, merged
  with reciprocal rank fusion), then an answer that cites the chunks it used.
- **GraphRAG**: a knowledge graph of the docs in plain PostgreSQL tables (modules, classes,
  functions, versions, concepts and how they relate), walked 2–3 hops with `WITH RECURSIVE`,
  then a cited answer plus the part of the graph it used.

The graph's node and edge types are defined in [`graph/ontology.md`](graph/ontology.md).

Models (Qwen on Alibaba Cloud Model Studio, through its OpenAI-compatible API):

- **Chat** (answers and graph extraction): `qwen3.8-flash`, with thinking turned off, at
  temperature 0 (the provider's default samples, and the same question then named other
  entities or dropped a step from one run to the next).
- **Embeddings**: `text-embedding-v4`, 768 dimensions, stored with pgvector.

The prompts are versioned template files in
[`src/docs_crawler/prompts/`](src/docs_crawler/prompts/README.md): extraction, the graph
question, and the cited answer (plus its GraphRAG rules). A changed prompt gets a new file.

Setup: put `QWEN_API_KEY` in `.env` (see `.env.example`). Without it everything starts and
only model calls fail, with a message naming the setting. Every model call goes through
`src/docs_crawler/llm/` and is stored with its tokens and cost in `model_calls`. All model calls,
from every worker, share one Redis rate limit (`MODEL_REQUESTS_PER_MINUTE`, default 60).
A model job that keeps failing becomes a dead letter like a crawl job, and an admin can
send it back from the same list.

Cost: `uv run python -m docs_crawler.cost_report > docs/cost-report.md` adds up
`model_calls` per purpose, model and stage (indexing, asking, evaluation). The committed
[`docs/cost-report.md`](docs/cost-report.md) covers everything up to the evaluation:
$9.86 in all, $9.52 of it indexing (graph extraction $8.82, embeddings $0.70).

Model jobs run on their own `model-worker` service, which reads only the `index`,
`extract` and `ask` queues, so slow model calls never hold up crawl jobs. It scales like
the crawl workers (`docker compose up -d --scale model-worker=2`), and `GET /api/health`
shows the jobs waiting in each queue (`model_queues`).

Indexing: each new page version a crawl saves is sent to be indexed right after it is
stored, for the sites in `INDEX_SITES` (the three documentation sites by default).
`docker compose exec api python -m docs_crawler.index_pending` queues an index job for
every version not indexed yet: the back-fill, and any version a crawl worker died before
sending (add `--site testsite` for the test site's pages). A model worker cuts each version into
chunks both ways (`section` and `window`), embeds only text it has not embedded before
(`embedding_cache`), and keeps only each page's newest version searchable.

Graph extraction: `docker compose exec api python -m docs_crawler.extract_pending` queues
an extract job for every current `section` chunk not extracted yet (the Python docs first,
then DevDocs, then MDN; `--limit N` for a test run). A model worker asks the LLM for the
chunk's facts, checks each one (`graph/checks.py`), stores the good ones with their
evidence and the bad ones with the reason (`rejected_extractions`), and caches the answer
(`extraction_cache`), so a chunk is never paid for twice. The calls mostly wait for the
model, so for the full run one container can make many at once with threads: set
`MODEL_WORKER_POOL=threads` and `MODEL_WORKER_CONCURRENCY=16` in `.env` and raise
`MODEL_REQUESTS_PER_MINUTE` within your account's limit.

Entity resolution: after an extraction run, `docker compose exec api python -m
docs_crawler.resolve_entities` joins short names to their full names (`loads` on the `json`
page becomes `json.loads`; the merge rules are in `graph/ontology.md`) and writes every
merge to the merge log (`kg_merge`). `graph/chains.sql` checks that the ontology's example
chains are connected; `graph/merge-check.md` is the hand check of 20 merges.

Graph updates: when a page's new version is indexed, the facts its older versions gave
are removed from the graph, with every edge and node no page supports any more, and the
new version's chunks are queued for extraction. A chunk whose text did not change is
answered from the extraction cache, without a model call.

Graph retrieval (`mode: graph` on `POST /api/ask`, `src/docs_crawler/graph/retrieval.py`):
the LLM names the entities the question mentions and the edge types it needs; the
entities are found by alias (exact, then trigram likeness); a `WITH RECURSIVE` walk
follows up to 3 hops from them, never through a Language node, taking at most 8 edges
from each node; the facts on forward chains of the wanted types come first. The chunks
behind the facts (up to 6, every hop in turn, the closest to the question first) and the
closest search hits (up to 8 sources in all) go to the model with the facts, and the ask
stores the subgraph it was shown. The first of the 6 chunks (up to 3) define the classes
and functions the question names: the line that opens the entry (`exception OSError`,
`json.loads(s, ...)`), since a fact says what a thing raises or inherits from but never
when it is raised.

Evaluation: `eval/questions.json` holds 30 questions (10 single fact, 6 multi-source,
8 multi-hop, 2 listing, 4 unanswerable), each with its expected answer and source URLs,
checked by hand against the pages (`eval/questions-check.md`). With the stack up, run
from the repository root on the host:

```bash
uv run python -m docs_crawler.evaluate --mode rag --chunker section   # or --mode graph, --chunker window
```

It asks every question through the API as the viewer, waits for the answers, and has
the answer model grade them against the expected answers
(`src/docs_crawler/prompts/judge.v1.md`). Per category it reports Recall@5 (an expected
page among the first 5 chunks retrieved), correctness, and refusals, and writes
`<out>/<mode>-<chunker>.md` and `.json` (`--out`, default `eval/results`).
`--judge-sheet` also writes 10 judge grades for a person to check.

Answers vary a little between runs even at temperature 0, so each mode was run 3 times
(`--out eval/results/round-1` to `round-3`) and the comparisons use the means:
`eval/results/chunking.md` (section vs window chunks) and `eval/results/rag-vs-graph.md`
(RAG vs GraphRAG per category, with the failures explained; on the multi-hop questions
GraphRAG answers 7.3 of 8, RAG 2 of 8). The judge's grades were checked by hand on 10 of
them (`eval/results/round-1/rag-section-judge-check.md`): agreed on 10 of 10.

## Prerequisites

- Git
- uv
- Docker Desktop
- Node 24 (only to work on the UI outside Docker)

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

   `postgres`, `redis`, `rabbitmq`, `testsite`, `api` and `ui` show `healthy`, `worker` shows `Up`, and
   `migrate` shows `Exited (0)`: it brought the database schema up to date and stopped.

| Service  | Address                                   | Login                                  |
|----------|-------------------------------------------|----------------------------------------|
| Postgres | `127.0.0.1:${POSTGRES_PORT}`              | `POSTGRES_USER` / `POSTGRES_PASSWORD`  |
| Redis    | `127.0.0.1:${REDIS_PORT}`                 | `REDIS_PASSWORD`                       |
| RabbitMQ | `127.0.0.1:${RABBITMQ_PORT}`, web UI on `127.0.0.1:${RABBITMQ_UI_PORT}` | `RABBITMQ_USER` / `RABBITMQ_PASSWORD` |
| Test site | `http://127.0.0.1:${TESTSITE_PORT}/docs/1` | none                                  |
| API      | `http://127.0.0.1:${API_PORT}/api/docs` (Swagger) | `ADMIN_*` or `VIEWER_*` (see "The API") |
| **Web UI** | **`http://127.0.0.1:${UI_PORT}`** (8081) | `ADMIN_*` or `VIEWER_*` (see "The web UI") |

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

It prints the crawl id. Only the local test site is configured so far; the real sites
come next.

Watch it work:

- `docker compose logs -f worker`: one line per page, e.g.
  `crawl=7 url=http://testsite:8000/docs/12 status=200 result=saved links=3 queued=2 remaining=41`
- the RabbitMQ web UI, queue `celery`: jobs waiting and in progress
- the `crawls` table: `status` becomes `finished`, with the queued, fetched and failed counts

## The API

The `api` service serves everything under `/api`; its interactive docs (Swagger) are at
`http://127.0.0.1:8000/api/docs`. Every route needs a login except `GET /api/health`,
which reports whether the database, Redis and RabbitMQ are up, how many jobs wait in the
queue, and how many workers answer (503 when a service is down).

**Users.** Two users come from `.env`: `ADMIN_USERNAME` / `ADMIN_PASSWORD` (an admin
starts crawls and retries dead letters) and `VIEWER_USERNAME` / `VIEWER_PASSWORD` (a
viewer only reads). They are written to the database, with Argon2id password hashes,
each time the API starts, so changing a password in `.env` and restarting the API is
enough. `JWT_SECRET` (at least 32 random characters) signs the login tokens.

**Logging in.** `POST /api/auth/login` sets two cookies that page scripts cannot read
(HttpOnly, SameSite=Strict): a 15-minute access token and a 7-day refresh token.
`POST /api/auth/refresh` swaps the refresh token for a new pair (a refresh token used
twice ends all of that user's sessions), and `POST /api/auth/logout` ends the session.
Not logged in gives 401, the wrong role 403, and more than 5 login attempts a minute
429. Set `COOKIE_SECURE=true` when the API is served over HTTPS.

With `curl` (the cookie jar keeps the session):

```
curl -c cookies.txt -H "Content-Type: application/json"      -d '{"username": "viewer", "password": "<VIEWER_PASSWORD from .env>"}'      http://127.0.0.1:8000/api/auth/login
curl -b cookies.txt http://127.0.0.1:8000/api/auth/me
curl http://127.0.0.1:8000/api/health
```

**What a logged-in user can read** (every role):

| Endpoint | What it gives |
|---|---|
| `GET /api/search?q=&site=` | Full-text search over each page's latest version (Postgres, GIN index): words match by their stem, `-word` excludes, `"..."` is a phrase; title matches rank higher. Snippets are HTML-escaped, matches in `<mark>` |
| `GET /api/search/hybrid?q=&site=&chunker=&limit=` | Hybrid search over the current chunks: the top 50 keyword matches (any of the question's words, rarer words weighing more) and the 50 nearest vectors, fused by reciprocal rank fusion (k = 60). Each hit has both ranks, the fused score and its cosine distance. A model worker embeds a new question (an `embed_query` job; the API waits up to 10 s), and the vector is cached in Redis, so a repeated question needs no job. If it can't be embedded in time (no API key, model down or busy, no worker free), the results are keyword matches only, with `vector: false` and the reason in `vector_error` |
| `POST /api/ask` `{question, site?, mode, chunker}` | Saves the question and queues its answer job on the `ask` queue (202 with the ask's id). A model worker searches, refuses when no chunk is close enough (`ANSWER_MAX_DISTANCE`), or answers from up to 8 numbered sources; citations to sources not sent, or with quotes not in the source, are removed. `mode: graph` also follows the knowledge graph (see above); at most 10 questions a minute per user |
| `GET /api/ask/{id}` | The ask: `pending`, `done`, `refused` or `failed`; the answer sentences with their citations (URL, heading, quote), what the checks removed, and the chunks found with their scores; in graph mode the subgraph (nodes, and edges with their confidence and the pages and text that state them). Only for the user who asked, or an admin |
| `GET /api/graph/nodes?q=&limit=` | Graph nodes whose name or alias matches: exact first, then by prefix or likeness |
| `GET /api/graph/nodes/{id}/neighbors?depth=&fan_out=` | The subgraph around a node, 1 or 2 hops, at most `fan_out` edges from each node, each edge with the pages and text that state it |
| `GET /api/documents?site=&limit=&offset=` | Each page's latest version, newest first, with the total |
| `GET /api/documents/{id}` | One version: its blocks, links, site fields, and whether the page was removed |
| `GET /api/documents/{id}/versions` | Every stored version of that page |
| `GET /api/documents/{id}/linked-from` | Documents that link to that page |
| `GET /api/pages/{page_id}/raw` | The page's latest answer: status, time and raw HTML |
| `GET /api/crawls`, `GET /api/crawls/{id}` | Crawls, newest first; one crawl's counters, documents stored, rejections and dead letters |

**What only an admin can do** (a viewer gets 403):

| Endpoint | What it does |
|---|---|
| `POST /api/crawls` | Start a crawl: `{"site": "python_docs", "mode": "full" or "incremental", "max_pages": 100}` (201). 409 if the site cannot be crawled now (a seed blocked by robots.txt, or no browser for DevDocs) |
| `GET /api/dlq?crawl_id=&retried=` | Dead letters: URLs that kept failing, with the last error and the attempts |
| `POST /api/dlq/{id}/retry` | Send one back for a fresh set of attempts (202); its crawl runs again until it ends. 409 if it was already sent back and has not ended yet |

```
curl -c admin.txt -H "Content-Type: application/json"      -d '{"username": "admin", "password": "<ADMIN_PASSWORD from .env>"}'      http://127.0.0.1:8000/api/auth/login
curl -b admin.txt -H "Content-Type: application/json" -d '{"site": "testsite", "max_pages": 50}'      http://127.0.0.1:8000/api/crawls
curl -b admin.txt http://127.0.0.1:8000/api/dlq
```

**Sending `POST /api/crawls` again is safe with an `Idempotency-Key`.** Send any unique
string (for example a UUID) per crawl you mean to start. If the answer is lost and you send
the same request with the same key, no second crawl starts: you get the first crawl back
with the header `Idempotent-Replayed: true`. The same key with a different site, mode or
page cap is a 422. Keys belong to the admin who sent them, and Postgres enforces them with
a unique constraint, so even two requests sent at the same moment start one crawl. The UI
sends a new key for each crawl, and the same key when it retries after a session refresh.

```
curl -b admin.txt -H "Content-Type: application/json" -H "Idempotency-Key: crawl-testsite-1"      -d '{"site": "testsite", "max_pages": 50}' http://127.0.0.1:8000/api/crawls
```

## The real sites

Three documentation sites, one theme (programming documentation):

| Site | What is crawled | How | Pages | Takes about |
|---|---|---|---|---|
| `mdn` (static) | MDN's JavaScript, HTML and HTTP reference sections | HTTP | up to 300 | 5 minutes |
| `python_docs` (paginated) | `docs.python.org/3/`, following each page's "Next" link | HTTP | up to 800 (about 570) | 10 minutes |
| `devdocs` (JavaScript) | the Python 3.15 and JavaScript docs | the shared headless browser | up to 250 | 13 minutes (1 page every 3 s) |

Every real site gets at most one request per second, all workers together, and obeys its
robots.txt. Put your real contact address in `CRAWLER_USER_AGENT` in `.env` first: sites
must be able to reach whoever runs the crawler. See `docs/compliance.md` for each site's
rules and licence.

```
docker compose exec worker python -m docs_crawler.start_crawl python_docs
docker compose exec worker python -m docs_crawler.start_crawl mdn
```

All crawls share one queue, so a crawl started while a long one runs waits behind it.
More workers do not make one site faster (its rate limit decides); they help when
several sites are crawled.

When a crawl has finished, check it: robots.txt violations (there must be none), the
busiest second and the smallest gap between requests, and why documents were rejected:

```
docker compose exec worker python -m docs_crawler.check_crawl 12 13
```

## The shared browser (DevDocs only)

DevDocs only works with JavaScript: its raw HTML says "DevDocs requires JavaScript to
run". So that one site is loaded in a real browser, while every other site is plain HTTP.
The `browser` service runs one headless Chromium (Playwright's `run-server`) for the
whole crawler, built from `Dockerfile.browser`; each worker connects to it, keeps one
browser context, and never loads images, fonts, media or stylesheets. A browser in every
worker would cost far more memory, and every site but one does not need it.

- A page counts as rendered when `div._page h1` appears; DevDocs' own "Page not found"
  view counts as a 404, because the app answers 200 for any address.
- A page that does not render in time is retried like any other timeout.
- The Playwright version is pinned to the same value in `uv.lock` (the workers' client)
  and in `Dockerfile.browser` (the server): they only work together at one version.

The browser tests load test site pages through the real `browser` service (with
`docker compose up -d` running); they are not part of `uv run pytest` or CI:

```
uv run pytest -m browser
```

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

## Benchmark: 1, 2, 4 (and 8) workers

![Pages per minute against workers](docs/benchmark/benchmark.png)

Each run is a full crawl of the test site's 602 pages. The test site answers every page after
200 ms, like a real site, and its rate limit is set to 1000 requests a second, so the rate
limit is not what is measured. Each worker count ran 3 times; the table shows the median
(every run is in [`docs/benchmark/results.csv`](docs/benchmark/results.csv)).

| Workers | Time    | Pages/minute | Speed-up | Efficiency |
|---------|---------|--------------|----------|------------|
| 1       | 148.5 s | 243          | x1.00    | 100%       |
| 2       | 77.1 s  | 469          | x1.93    | 96%        |
| 4       | 39.1 s  | 924          | x3.80    | 95%        |
| 8       | 24.2 s  | 1,489        | x6.12    | 77%        |

**Up to 4 workers the speed grows almost perfectly.** A page takes a worker about 250 ms, and
200 ms of that is waiting for the answer. Waiting costs nothing, so more workers simply wait
side by side. The containers used about 1.5 of Docker's 4 CPUs even at 8 workers, so the CPU
is not the limit.

**At 8 workers it flattens (77%).** The crawl still reaches full speed within 2 seconds and
ends 0.25 s after its last page, so the start and the end are not the cause. At full speed
each page takes 0.31 s instead of 0.25 s. Sampling what the database sessions waited on
during an 8-worker run showed why: about half of the waits were for a lock on one row, the
crawl's own counters (`UPDATE crawls SET pages_fetched = pages_fetched + 1`), which every
worker updates after every page, so they take turns. Almost all the rest were waits for the
commit to reach the disk, one per page. Both are shared by all workers, so they grow with
the worker count. Keeping the counters in Redis (or adding them up when they are read) and
saving pages in small batches would push the bend further out.

**More workers do not mean more traffic to a site.** The same benchmark with the test
site's rate limit at 2 requests a second, 4 workers and 120 pages: 119 pages a minute (the
limit allows 120), at most 2 requests in any second, and the smallest gap between two
requests 0.50 s. The limit is shared by all workers through Redis, so adding workers cannot
raise it.

Run it yourself with the stack up (about 15 minutes; it puts the stack back to `.env`'s
settings and 1 worker at the end):

```
uv run python -m docs_crawler.benchmark --workers 1 2 4 --runs 3     --out docs/benchmark/results.csv --chart docs/benchmark/benchmark.png
uv run python -m docs_crawler.benchmark --workers 4 --runs 1 --rate 2 --max-pages 120     --out rate-capped.csv
```

## Autoscaling (bonus)

The `autoscaler` service adds and removes workers by itself, from the number of jobs waiting
in the queue. It is off by default; start it with:

```
docker compose --profile autoscale up -d
docker compose logs -f autoscaler
```

Every 10 seconds it reads the jobs **ready** in the crawl queue from RabbitMQ's management
API, counts the running workers, and runs `docker compose up --scale worker=N` itself:

- **One worker per 20 ready jobs**, between 1 and 4 (`AUTOSCALE_*` in `.env`).
- **Up at once, down slowly:** it adds workers as soon as jobs pile up, but removes only one
  at a time, and only 60 seconds after the last change, so a short dip does not stop
  workers that are needed again a moment later.
- **Only ready jobs count.** Jobs waiting for a rate-limit slot or a retry wait with a worker
  as delayed messages; more workers would not make them go faster.

On a 602-page crawl of the test site (200 ms per page) it went from 1 to 2 workers at 39
ready jobs, to 4 at 94, and the crawl finished in 78 seconds; afterwards it went down to 3,
2 and 1, one step a minute. Each decision is one log line:

```
INFO ready=94 workers=2 target=4 (up to 4)
INFO ready=0 workers=4 target=4 (1 would do; waiting 10 s more)
INFO ready=0 workers=4 target=3 (down one, towards 1)
```

How it works: the container is Docker's CLI image plus Python, running
`src/docs_crawler/autoscaler.py`, which uses only the standard library. It reads its own
compose project from its container's labels, so it scales the right stack, and it gets the
project files (read-only) so `docker compose` adds workers exactly as `--scale` does.
While it runs, it owns the worker count: a manual `--scale` is changed back at its next check.

**Security:** it controls Docker through the mounted Docker socket, which is root-level access
to the host's Docker. That is acceptable for a local demo. In production the orchestrator
scales on the same signal instead (for example Kubernetes with KEDA reading the RabbitMQ
queue length), and no container gets the socket.

## Politeness: robots.txt and the shared rate limit

**robots.txt.** Before a link is queued, the crawler asks the site's robots.txt whether it
may fetch it; a disallowed link is logged (`skipped by robots.txt: ...`) and never queued,
and a disallowed seed stops the crawl before it starts. Each site's robots.txt is fetched
about once an hour and shared by all workers through Redis. A missing robots.txt (404)
allows everything; one that fails (5xx, 429, no answer) blocks the site for 5 minutes,
then it is asked again. The test site's robots.txt disallows `/docs/hidden/`.

**Rate limit.** Every request to a site, robots.txt included, first takes a token from the
site's bucket in Redis. The bucket refills at the site's rate, and one Lua script checks
and takes a token for all workers at once, so 4 workers (or 40) together never go faster
than the site allows: more workers only help while the site's limit is not reached. A
`Crawl-delay` in robots.txt can only slow the crawler down. A worker that would wait more
than a second puts the job back in the queue with that delay instead of sleeping.

The test site's rate is `TESTSITE_REQUESTS_PER_SECOND` in `.env` (default 20). To watch the
limit hold, set it to `1`, then:

```
docker compose up -d --scale worker=4
docker compose exec worker python -m docs_crawler.start_crawl testsite --max-pages 30
```

The crawl takes about 30 seconds whatever the number of workers. Fetches per second in
crawl 7 (no second has more than 1):

```sql
SELECT date_trunc('second', fetched_at) AS second, count(*) FROM fetches
WHERE crawl_id = 7 GROUP BY 1 ORDER BY 2 DESC LIMIT 5;
```

## Retries and the dead-letter queue

A fetch that fails for a reason that may pass (429, a 5xx error, a timeout, a refused
connection) saves nothing and is tried again later: the job goes back to the queue with
a random wait that grows with each attempt (up to 2 s, then up to 4 s, ... at most 60 s),
and never shorter than the `Retry-After` the site sent. After `CRAWLER_MAX_ATTEMPTS`
attempts (default 4), or at once for an error that will not pass (or a site asking to
wait more than 10 minutes), the URL becomes a **dead letter**: a row in `dead_letters`
with the URL, the last error and the number of attempts.

```sql
SELECT id, crawl_id, url, attempts, last_error, retried_at FROM dead_letters ORDER BY id DESC;
```

An admin sends one back for a fresh set of attempts; its crawl runs again until it ends:

```
docker compose exec worker python -m docs_crawler.retry_dead_letter 3
```

If Postgres or Redis is down, the workers keep retrying their jobs with growing waits
and the crawl goes on when it is back: nothing is lost (`docker compose stop postgres`
in the middle of a crawl shows it).

Try each case on the test site with `--seed` (the flaky keys count calls, so use a new
key each time):

```
# never answers: 4 timeouts of 30 s, then a dead letter
docker compose exec worker python -m docs_crawler.start_crawl testsite --seed http://testsite:8000/hang
# 429 twice with Retry-After: 5, then works: each retry waits 5 s
docker compose exec worker python -m docs_crawler.start_crawl testsite --seed "http://testsite:8000/flaky/a1?fail=2&retry_after=5&status=429"
# 9 failures: a dead letter, which works after two admin retries
docker compose exec worker python -m docs_crawler.start_crawl testsite --seed "http://testsite:8000/flaky/b1?fail=9"
```

## Versions and re-crawls

Every crawl stores each page's answer, and the cleaned content becomes a version only if
it changed:

- a page seen for the first time is stored as **version 1**;
- a page whose cleaned content changed gets the **next version**; old versions are kept,
  and each new version adds a row to `document_events` for later processing;
- a page whose content did not change stores nothing new;
- a page that answers 404 or 410 is **marked removed** (`pages.removed_at`), never
  deleted, and is no longer removed if it comes back.

A crawl is `full` (download every page) or `incremental`:

```
docker compose exec worker python -m docs_crawler.start_crawl testsite --mode incremental
```

An incremental crawl sends each page's `ETag` / `Last-Modified` back; an unchanged page
answers `304 Not Modified` and nothing is downloaded. The crawl still reaches every page:
for a 304, it follows the links of the stored version.

A full crawl that started from the site's own seeds and stopped before its page cap has
seen the whole site, so it also marks removed the pages it did not see. A crawl started
with `--seed` or cut short by `--max-pages` marks nothing: it may have missed pages that
still exist.

Known limit: a page that changes back to an older content is not stored again, because
each content is kept once per page and that older version already holds it.

Try it on the test site's editable pages (page 1 links to them):

```
docker compose exec worker python -m docs_crawler.start_crawl testsite
curl -X PUT --data-binary "New text." http://127.0.0.1:8080/editable/intro
docker compose exec worker python -m docs_crawler.start_crawl testsite --mode incremental
curl -X DELETE http://127.0.0.1:8080/editable/changelog
docker compose exec worker python -m docs_crawler.start_crawl testsite --mode incremental
```

```sql
SELECT d.version, d.content_hash, d.crawled_at FROM documents d JOIN pages p ON p.id = d.page_id
WHERE p.url = 'http://testsite:8000/editable/intro' ORDER BY d.version;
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

## Sample export

`export/` holds a sample of the crawled data: for each real site its first 120 pages by
URL (so DevDocs' sample is its JavaScript docs), one JSON document per line, plus the
test site's pages that have several versions. `export/README.md` lists the counts and
explains each field. Every line is a cleaned document as the schema defines it, with its
blocks (headings, paragraphs, lists, code and tables with rows and columns), links and
site fields.

To make it again from your own crawls (run on your PC, with the services up):

```
uv run python -m docs_crawler.export_sample --per-site 120 --out export
```

## Database dump

The whole database (pages, versions, chunks with their embeddings, the knowledge graph,
asks, model calls) is one file, too big for git:
[`docs-crawler-2.0.0.dump`](https://github.com/RaefKrayem/docs-crawler/releases/download/v2.0.0/docs-crawler-2.0.0.dump)
on the [`v2.0.0` release](https://github.com/RaefKrayem/docs-crawler/releases/tag/v2.0.0),
with its checksum in
[`SHA256SUMS`](https://github.com/RaefKrayem/docs-crawler/releases/download/v2.0.0/SHA256SUMS).
It holds no passwords or sessions: the API sets the admin's and viewer's passwords from
your `.env` when it starts.

To restore it, from the repository root with both files there:

1. Check the download: `sha256sum -c SHA256SUMS` prints `docs-crawler-2.0.0.dump: OK`
   (in PowerShell, compare `Get-FileHash docs-crawler-2.0.0.dump` with the file's line).
2. Create `.env` as in "Run locally", step 1.
3. Start only Postgres, on an empty volume (`down -v` deletes the data of an earlier run):

   ```
   docker compose down -v
   docker compose up -d postgres
   ```

4. Copy the file in and restore it:

   ```
   docker compose cp docs-crawler-2.0.0.dump postgres:/tmp/docs-crawler.dump
   docker compose exec postgres sh -c 'pg_restore --no-owner -U $POSTGRES_USER -d $POSTGRES_DB /tmp/docs-crawler.dump && rm /tmp/docs-crawler.dump'
   ```

5. Start the rest: `docker compose up -d --build`. `migrate` finds the schema already up
   to date.

To make the file again from your own data (run on your PC, with the services up):

```
uv run python -m docs_crawler.dump_database --out docs-crawler.dump
```

It restores the database into an empty scratch database inside the postgres container
(which proves the dump restores), removes the password hashes and sessions there, and
dumps that copy. Your database is only read.

## The web UI

Open `http://127.0.0.1:8081` (`UI_PORT`) and log in with `ADMIN_USERNAME` / `ADMIN_PASSWORD`
or `VIEWER_USERNAME` / `VIEWER_PASSWORD` from `.env`.

**The dashboard**, for both roles, asks the API again every 2 seconds:

- **Health:** the database, Redis and RabbitMQ (up or down), jobs waiting in the queue, and
  the workers that answer. Scale the workers and the number follows within seconds.
- **Crawls:** the last 20, with their status and progress (pages done out of pages queued so
  far, failures in red). Click one for its results: documents stored, rejections and their
  reasons, dead letters.

**Admins also get:**

- **Start a crawl:** site, full or incremental, and an optional page cap. The API's own message
  is shown when it refuses (a cap above the site's, a seed blocked by robots.txt, DevDocs
  without the browser).
- **Dead letters:** URLs that kept failing, with the last error and the attempts, and a
  **Retry** button that sends one back to the workers.

A viewer does not see these. Hiding them is only a convenience: the API itself answers 403 to
a viewer.

**Search** (both roles): words in websearch syntax (`"exact phrase"`, `or`, `-word`), an
optional site filter, ranked results with the matches highlighted. The query and the filter
are kept in the address, so a search can be shared and the Back button works.

**Ask** (both roles): a question, **RAG** or **GraphRAG**, and an optional site. A model
worker answers it; the page asks the API every 2 seconds until the answer is ready, and the
ask's id stays in the address, so an answer survives a reload and can be shared.

- every sentence carries the numbers of its sources; a number jumps to that source, which
  shows the URL (it opens the real page), its heading, the quoted text, and a link to the
  crawled copy;
- a refused answer shows the reason (no chunk close enough, or the sources do not answer);
  what the citation checks took out is listed under the answer;
- **GraphRAG** also lists the graph facts it used: the names it started from and each fact
  with the page that states it.

**Graph** (both roles): find a node by name or alias, pick it, and its neighbourhood is
drawn (Cytoscape), 1 or 2 hops, each node colored by its type and labelled with its name.
Click a node to add its own neighbours to the drawing; click an edge to see the pages and the
text that state the fact, with its confidence. The same facts are listed as text under the
drawing. The search, the node and the depth stay in the address.

**A document page** (open one from the search or from an answer's sources):

- the title, site, version, crawl time, the source URL, the site's own fields (for example the
  Python module), and a **removed** badge when the page is gone;
- the cleaned content block by block: headings, paragraphs, lists, code, and **tables as real
  tables**;
- **Versions:** every stored version with its time and content hash; click one to read it;
- **Linked from:** the stored pages that link here;
- the raw HTML of the latest fetch, loaded only when opened.

All page text is shown as text. The one exception is the search highlights: the API escapes
the text before it adds the `<mark>` tags, and the UI lets nothing but `<mark>` through.

**How it is served:** the `ui` container is nginx with the built app (`ui/Dockerfile`). It
passes `/api` on to the `api` service unchanged (`ui/nginx.conf`), so the app and the API
share one origin and the browser sends the session cookies with every call. nginx also sends
`Content-Security-Policy: default-src 'self'; frame-ancestors 'none'` (plus the hash of the one
`<style>` rule Cytoscape adds),
`X-Content-Type-Options: nosniff` and `Referrer-Policy: same-origin`.

### Working on the UI

Vite's dev server reloads the page on every change. It runs on `http://127.0.0.1:5173` and
passes `/api` on to the API at `127.0.0.1:8000`, so start the stack first
(`docker compose up -d`). It needs Node 24:

```
cd ui
npm ci
npm run dev
```

The session lives in HttpOnly cookies the browser sends by itself; when the 15-minute access
cookie expires, the app swaps the refresh cookie for a new pair and repeats the call, once.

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

The UI's checks, the same ones CI runs:

```
cd ui
npm ci
npm run lint
npm run typecheck
npm run build
```
