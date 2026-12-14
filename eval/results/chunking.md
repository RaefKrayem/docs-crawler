# Chunking comparison: `section` vs `window` (RAG mode)

The same 30 questions (`eval/questions.json`) through the API in RAG mode, with each
chunker, 3 times on 14-12-2026; the answers are graded by the judge model
(`src/docs_crawler/prompts/judge.v1.md`), with the chat model at temperature 0. Full
results: `round-1/` to `round-3/` (`rag-section.md`, `rag-window.md` in each).

- `section`: one chunk per heading section, about 500 tokens; a longer section is split
  at sentence or block boundaries, repeating a sentence or two.
- `window`: about 300 tokens, overlapping the previous window by about 50, cut at
  sentence and block boundaries whatever the headings.

(`src/docs_crawler/rag/chunking.py`. In both, each chunk starts with its site, page title
and heading path, and each table is its own chunk.)

## Per category: mean of 3 rounds

| Category | Questions | Recall@5 section | Recall@5 window | Correct section | Correct window |
|---|---|---|---|---|---|
| single_fact | 10 | 100% | 100% | 8.7 (10, 8, 8) | 9.7 (9, 10, 10) |
| multi_source | 6 | 100% | 100% | 4.0 (4, 4, 4) | 3.0 (3, 3, 3) |
| multi_hop | 8 | 100% | 100% | 2.0 (2, 2, 2) | 1.3 (1, 2, 1) |
| listing | 2 | 100% | 100% | 1.7 (2, 1, 2) | 2.0 (2, 2, 2) |
| unanswerable | 4 | - | - | 4.0 | 4.0 |
| **total** | **30** | **100%** | **100%** | **20.3 (22, 19, 20): 68%** | **20.0 (19, 21, 20): 67%** |

Recall@5 is the same in every round: retrieval does not depend on the model, only the
answers vary.

## The questions that differ

Grade in rounds 1 to 3: ✓ correct, ✗ wrong, R refused.

| Id | Category | Section | Window | What the judge saw |
|---|---|---|---|---|
| q12 | multi_source | ✓✓✓ | ✗✗✗ | window answers describe the json module but never name `json.dumps` |
| q18 | multi_hop | ✓✓✓ | ✗✓✗ | window answers say a Task is "a Future-like object", not that it inherits from Future |
| q01 | single_fact | ✓✗✗ | ✓✓✓ | section answers said "a JSON formatted string" twice without naming the type `str` |
| q04 | single_fact | ✓RR | R✓✓ | both refused it in some rounds ("the sources do not answer the question") |
| q25 | listing | ✓✗✓ | ✓✓✓ | section's round-2 answer listed none of the primitives |

The two differences that hold in every round, q12 and q18, both go to `section`, and both
are about naming a function or class and what it is. The likely reason, not checked chunk
by chunk: a section keeps an entry together with its heading, while a 300-token window
can cut it from its name. The differences the other way, q01, q04 and q25, change from
round to round in the same mode, and q01 is the judge being strict about wording.

Both fail the same 6 multi-hop chains in every round (q17, q19 to q23). Each chain starts
on a library page and ends on the built-in exceptions page. The question names the
library page's subject, so that page's chunks take the first places, and the chunk with
the last step does not reach the 8 sources: in hybrid search, the chunk defining
`AttributeError` ranks 10th for q20, the one defining `ValueError` 13th for q19. Recall@5
does not see it: the spec counts a question when *an* expected page is in the top 5, and
the first page always is (for q19 the exceptions page is too, through a chunk about other
exceptions). This is what graph retrieval is for ([`rag-vs-graph.md`](rag-vs-graph.md)).

## Decision

`section` stays the default for RAG answers (`chunker` of `POST /api/ask` and
`GET /api/search/hybrid`). The totals tie (20.3 and 20.0 of 30), but the differences that
repeat in every round favour `section`, on the multi-source and multi-hop questions where
a whole entry has to stay in one piece, while `window`'s lead on single facts comes from
answers that change between rounds. Graph extraction also uses `section` chunks. The cost
is more input: 92,567 tokens for the 30 questions against 78,210 with `window`.

## Refusal cut-off (`ANSWER_MAX_DISTANCE`)

The closest chunk's cosine distance for each question (the same in all 3 rounds):

| | Answerable (26) | q27 Kubernetes | q28 France | q29 Rust | q30 Python 4.0 |
|---|---|---|---|---|---|
| section | 0.136 to 0.355 | 0.739 | 0.694 | 0.388 | 0.281 |
| window | 0.165 to 0.365 | 0.755 | 0.712 | 0.354 | 0.288 |

No distance refuses the four unanswerable questions without refusing answerable ones:
"Which new syntax did Python 4.0 introduce?" is as close to the Python docs as a real
question. The cut-off stays at **0.5**: it refuses the two off-topic questions (q27, q28)
without a model call and is well above every answerable question (0.365 at most); the
model refuses q29 and q30 because the sources do not answer them, in every round.
