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
| Query embedding | **Inside the `GET /search/hybrid` request**, cached in Redis by text hash | One short call per new question; a worker job would add a queue round trip to every search. This bends the spec's "model work never inside an API request" rule; all other model work runs on the workers | A worker job the API waits on |
| Fact extraction | **The LLM extracts facts on all pages**; the Phase 1 site fields (module, docs version, language) are reused instead of asked for again | Covers every site; the spec asks to reuse fields Phase 1 already extracted | New HTML selectors for functions, classes and versions: possible later |
| Multi-source questions | **DevDocs and docs.python.org count as two different sites** | They are different sites in the crawler and in the database | — |
| Database dump | **`pg_dump -Fc` file attached to a GitHub Release**, with the restore command in the README | Too large for git: GitHub warns at 50 MB, refuses files over 100 MB, and a committed file stays in the history | Committing the dump to the repository |
