# Model cost

Every paid model call from 2026-12-10 to 2026-12-14, from `model_calls`, at the prices in `src/docs_crawler/llm/costs.py`.

| Stage | Purpose | Model | Calls | Input tokens | of which cached | Output tokens | Cost (USD) |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| indexing | embed_documents | text-embedding-v4 | 4,334 | 10,041,499 | 0 | 0 | 0.7029 |
| indexing | extract | qwen3.8-flash | 19,076 | 19,046,573 | 0 | 12,682,990 | 8.8180 |
| asking | answer | qwen3.8-flash | 846 | 2,147,133 | 429,312 | 101,040 | 0.3120 |
| asking | embed_query | text-embedding-v4 | 57 | 1,054 | 0 | 0 | 0.0001 |
| evaluation | judge | qwen3.8-flash | 482 | 167,537 | 0 | 10,969 | 0.0303 |

| Stage | Cost (USD) |
| --- | ---: |
| indexing | 9.5209 |
| asking | 0.3121 |
| evaluation | 0.0303 |
| **total** | **9.8633** |

Asking includes the questions the evaluation asks; evaluation is only the judge. Costs are the tokens each call reported times the list prices, so the provider's free quota and discounts are not taken off.
