"""Every call to a language or embedding model goes through this package.

`interface` has what the rest of the app depends on (`ChatModel`, `Embedder`), so the
model can be swapped; `qwen` is the implementation used now. Each paid call is recorded
with its tokens and cost (`recording`), and each failure is classified with the Phase 1
retry rules (`errors`), so model jobs retry and dead-letter like crawl jobs.
"""
