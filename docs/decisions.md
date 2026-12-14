# Phase 2 decisions

Choices made while building Phase 2, with the reason for each. The report's technology
section is written from this file.

## 2026-12-08

| Topic | Decision | Why | Rejected alternative |
|---|---|---|---|
| Track | **Track 1, GraphRAG** | Graded up to 100; the docs are full of chains of facts (raises → inherits from) that a graph can follow | Track 2, structured extraction: capped at 85 |
| Model provider | **Qwen on Alibaba Cloud Model Studio**, international (Singapore) region, through its OpenAI-compatible API with the `openai` library | About 3× cheaper than Gemini; chat and embeddings from one account; strict JSON-schema output; the OpenAI-compatible API keeps the model easy to swap | Gemini (`gemini-3.5-flash-lite` + `gemini-embedding-001`): about 3× the price when paid, and the free tier's daily limit is likely too low for one night of extraction |
| Chat model | **`qwen3.8-flash`, thinking off** (`enable_thinking: false`) for answers, extraction and the judge; backup `qwen-flash` | Thinking is on by default, billed as output tokens and slower; these tasks don't need it | `qwen3.7-plus` and the `max` models: 3–40× the price |
| Embedding model | **`text-embedding-v4`, 768 dimensions** | Cheap; 768 dimensions keep the vectors small and fit pgvector's HNSW index | `nomic-embed-text` on Ollama: runs locally, but far too slow on this laptop |
| Query embedding (replaced on 2026-12-14, below) | **Inside the `GET /search/hybrid` request**, cached in Redis by text hash | One short call per new question; a worker job would add a queue round trip to every search. This bends the spec's "model work never inside an API request" rule; all other model work runs on the workers | A worker job the API waits on |
| Fact extraction | **The LLM extracts facts on all pages**; the Phase 1 site fields (module, docs version, language) are reused instead of asked for again | Covers every site; the spec asks to reuse fields Phase 1 already extracted | New HTML selectors for functions, classes and versions: possible later |
| Multi-source questions | **DevDocs and docs.python.org count as two different sites** | They are different sites in the crawler and in the database | — |
| Database dump | **`pg_dump -Fc` file attached to a GitHub Release**, with the restore command in the README | Too large for git: GitHub warns at 50 MB, refuses files over 100 MB, and a committed file stays in the history | Committing the dump to the repository |

## 2026-12-10: Qwen API checked with a real key

One real chat call and one embedding call (`assignments/qwen-probe.py`, Singapore region),
plus the prices and limits shown in the Model Studio console.

| What | Result |
|---|---|
| Strict JSON schema, thinking off | `qwen3.8-flash` returned JSON that passed `model_validate_json`; `finish_reason: stop`; 2.1 s |
| Usage fields | `prompt_tokens`, `completion_tokens` and `cached_tokens` are reported; `reasoning_tokens` is not reported with thinking off, so no thinking is billed |
| Embeddings | `text-embedding-v4` with `dimensions=768` returns 768 numbers per text, already normalized to length 1; works without a document/query type |
| Prices (USD per 1M tokens) | `qwen3.8-flash`: 0.15 input, 0.47 output, 0.016 cached input. `text-embedding-v4`: 0.07. Same as `llm/costs.py` |
| Rate limits | `qwen3.8-flash`: dynamic limits, 2,500,000 tokens/min at the lowest spend tier, 15,000 requests/min on its model page. `text-embedding-v4`: 1,800 requests/min, 1,000,000 tokens/min |
| Not seen yet | A real 429 and whether it carries a retry delay: the limits are far above our use, so the shared limit (`MODEL_REQUESTS_PER_MINUTE`) is what slows us down, not Alibaba |

| Topic | Decision | Why | Rejected alternative |
|---|---|---|---|
| Shared model rate limit | **Default stays 60 requests/min**; it can be raised for the one-off runs | 60/min already fits ~10,000 extraction calls in about 3 hours. The tightest real limit is the embedding model's 1,000,000 tokens/min: a batch of 10 chunks is at most ~15,000 tokens, so up to ~60 embedding calls/min is safe even for the largest chunks | Setting it near Alibaba's limits: a burst of large batches could hit the token limit |

## 2026-12-14: query embedding moves to the model worker

| Topic | Decision | Why | Rejected alternative |
|---|---|---|---|
| Query embedding | **An `embed_query` job on the `ask` queue**; the API waits for the reply on a Redis list (BLPOP) for at most 10 s, then answers with keyword matches only. The job expires with the wait; a failed call is not retried or dead-lettered. Repeated questions still come from the Redis cache, with no job | Meets the spec's "model work never inside an API request" rule. Measured: a new question takes about 1.7-2.6 s with the round trip, a cached one 0.3 s; with no worker running the search returns keyword matches after 10 s instead of failing | Keeping the call inside the request (the Dec 8 decision): simpler, but breaks the rule. A separate `query` queue: one more queue for the worker to read, for no gain while a search is as interactive as an ask |
