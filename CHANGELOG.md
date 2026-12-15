# Changelog

All notable changes to docs-crawler are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html): the API under `/api`, the
settings in `.env` and the database's data are the public interface.

## [Unreleased]

## [2.0.0] - 2026-12-15

Questions in plain language, answered from the crawled pages with citations, by hybrid
search (RAG) or by following a knowledge graph built from the pages (GraphRAG).

### Changed

- **Breaking:** `GET /api/dlq` and `POST /api/dlq/{dead_letter_id}/retry` also return model
  jobs' dead letters. `crawl_id` and `url` can now be `null`, and each item has a new `kind`
  (`crawl`, `index`, `extract` or `ask`) and `job_key`. A client that reads `crawl_id` or
  `url` as always set must handle `null`.
- Each crawl worker queues a new page version to be indexed as soon as it stores it.
- `GET /api/health` also reports the length of each model queue.
- The OpenAPI document's version is the package version.
- The UI's top bar stays on screen while a page scrolls.

### Added

- A `model-worker` service for the `index`, `extract` and `ask` queues. Model jobs are
  retried with backoff and end as dead letters an admin can retry, like crawl jobs. All
  model workers share one rate limit in Redis (`MODEL_REQUESTS_PER_MINUTE`).
- A model interface with Qwen (`qwen3.8-flash` for answers and extraction,
  `text-embedding-v4` for embeddings), set by the `QWEN_*`, `LLM_*` and `EMBED_MODEL`
  settings. Every call's tokens and cost are recorded (`model_calls`);
  `python -m docs_crawler.cost_report` adds them up.
- Chunking of each page version two ways (`section` and `window`), embeddings stored with
  pgvector (HNSW index), and caches by content hash, so unchanged text is never embedded or
  extracted twice. Only a page's newest version is searchable.
- `GET /api/search/hybrid`: keyword and vector search fused by reciprocal rank, with a
  site filter and both ranks in each result.
- `POST /api/ask` and `GET /api/ask/{ask_id}`: answers that cite their sources (URL and
  quote). Citations to sources not sent, or with quotes not in the source, are removed;
  the answer is refused when the sources do not answer the question. At most 10 questions
  a minute per user.
- A knowledge graph in plain PostgreSQL tables (ontology in `graph/ontology.md`: 7 node
  types, 10 edge types). Facts are extracted per chunk on the `extract` queue, checked
  against the ontology, and stored with their evidence (chunk, version, URL, quote). Short
  names are merged into full names (`python -m docs_crawler.resolve_entities`), and a new
  page version replaces its old facts.
- GraphRAG: `mode: graph` on `POST /api/ask` follows the graph up to 3 hops with a
  `WITH RECURSIVE` walk and returns the subgraph it used. `GET /api/graph/nodes` finds
  nodes by name; `GET /api/graph/nodes/{node_id}/neighbors` returns the subgraph around one.
- UI: an Ask page laid out as a chat, with a RAG / GraphRAG switch and numbered citations,
  and a graph view (Cytoscape.js) where clicking an edge shows the pages that state it.
- Evaluation: 30 questions checked by hand (`eval/questions.json`) and
  `python -m docs_crawler.evaluate`, which reports Recall@5, correctness and refusals per
  category. Results for both modes and both chunkers are in `eval/results/`.
- `python -m docs_crawler.dump_database`: the whole database in one file, without password
  hashes or sessions.
- Model prompts as versioned template files in `src/docs_crawler/prompts/`.
- Database migrations `0006` to `0010`.
- The report (`docs/report.pdf`) covers both phases.

### Fixed

- A table row too long for one chunk is rewritten as several whole rows.
- Vector search looks at enough index entries to return the nearest chunks.
- The chat model is called at temperature 0.
- Graph questions also get the chunks that define the classes and functions they name.

### Upgrading from 1.0.0

1. Add the new settings to `.env` from `.env.example`. Only `QWEN_API_KEY` has no default:
   without it the API still serves keyword search, but nothing is indexed or answered.
2. Run `docker compose up -d --build`. The `migrate` service applies migrations `0006` to
   `0010`, and the `model-worker` service starts.
3. Index the pages crawled before the upgrade, in order:
   `docker compose exec api python -m docs_crawler.index_pending`, then
   `docker compose exec api python -m docs_crawler.extract_pending`, then
   `docker compose exec api python -m docs_crawler.resolve_entities`.
   Indexing the three sites cost about $10 (`docs/cost-report.md`). To skip it, restore the
   database dump attached to the release instead (README, "Database dump").
4. Update any client of `/api/dlq` for the `null` values above.

## [1.0.0] - 2026-12-04

The distributed crawler: three documentation sites crawled by stateless workers, cleaned
into structured, versioned documents, and served through an authenticated API and a web UI.

### Added

- Crawling of MDN (static HTML), DevDocs (rendered in one shared headless browser) and the
  Python docs (followed by their next-page links), plus a local test site that serves
  delays, errors, `429`s and editable pages on demand.
- Stateless Celery workers on RabbitMQ that share only the queue, PostgreSQL and Redis, so
  `docker compose up --scale worker=4` works. An optional autoscaler sets the number of
  workers from the queue length.
- A per-host rate limit shared by all workers (a token bucket in Redis), robots.txt checks
  with a Redis cache, URL normalization and a shared set of seen URLs.
- Retries with exponential backoff and jitter on `429`, `503` and connection errors,
  honouring `Retry-After`, and dead letters that an admin can retry.
- Pages cleaned into blocks (headings, paragraphs, lists, code, tables as rows and columns),
  validated against a schema, with site-specific fields. Invalid documents are rejected
  with a logged reason.
- Change detection by content hash and by ETag and Last-Modified: only changed content
  creates a new version, old versions are kept, and vanished pages are marked removed.
- Raw HTML, status codes, fetch times and the links between pages are stored.
- An API with OpenAPI docs and two roles, `admin` and `viewer`: documents and their
  versions, crawls, dead letters, and full-text search with highlighted snippets.
  `POST /api/crawls` accepts an `Idempotency-Key`.
- A web UI: login, a live dashboard, search with a site filter, and a document page with
  its versions and the pages that link to it.
- A crawl benchmark with 1, 2 and 4 workers, a sample export, and CI that runs lint, type
  checks, unit and integration tests, and builds the images on every push.

[Unreleased]: https://github.com/RaefKrayem/docs-crawler/compare/v2.0.0...HEAD
[2.0.0]: https://github.com/RaefKrayem/docs-crawler/compare/v1.0.0...v2.0.0
[1.0.0]: https://github.com/RaefKrayem/docs-crawler/releases/tag/v1.0.0
