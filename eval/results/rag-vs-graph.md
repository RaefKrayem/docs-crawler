# RAG vs GraphRAG

The same 30 questions (`eval/questions.json`) through `POST /api/ask` in each mode, both
on `section` chunks, 3 times on 14-12-2026; the answers are graded by the same judge
(`src/docs_crawler/prompts/judge.v1.md`), with the chat model at temperature 0. Full
results: `round-1/` to `round-3/` (`rag-section.md`, `graph-section.md` in each).

- **RAG:** hybrid search (keyword + vector, fused by rank); the 8 closest chunks go to the
  model.
- **GraphRAG:** one model call names the entities and relations in the question; the walk
  starts at those nodes and follows up to 3 hops (`src/docs_crawler/graph/retrieval.py`).
  The model gets the facts it found and up to 6 chunks: first the chunks that define the
  classes and functions the question names (up to 3), then the chunks behind the facts;
  the closest search hits fill the remaining places, 8 sources in all (`_graph_prompt` in
  `src/docs_crawler/rag/asking.py`).

## Per category: mean of 3 rounds

| Category | Questions | Recall@5 RAG | Recall@5 GraphRAG | Correct RAG | Correct GraphRAG |
|---|---|---|---|---|---|
| single_fact | 10 | 100% | 90% | 8.7 (10, 8, 8) | 8.0 (8, 8, 8) |
| multi_source | 6 | 100% | 100% | 4.0 (4, 4, 4) | 4.3 (5, 4, 4) |
| multi_hop | 8 | 100% | 100% | 2.0 (2, 2, 2) | **7.3 (8, 7, 7)** |
| listing | 2 | 100% | 50% | 1.7 (2, 1, 2) | 2.0 (2, 2, 2) |
| unanswerable | 4 | - | - | 4.0 | 4.0 |
| **total** | **30** | **100%** | **92%** | **20.3 (22, 19, 20): 68%** | **25.7 (27, 25, 25): 86%** |

## The questions that differ

Grade in rounds 1 to 3: ✓ correct, ✗ wrong, R refused.

| Id | Category | RAG | GraphRAG | Why |
|---|---|---|---|---|
| q01 | single_fact | ✓✗✗ | ✓✓✓ | RAG said "a JSON formatted string" twice without naming the type `str` |
| q04 | single_fact | ✓RR | RRR | both refuse it most of the time: "the sources do not answer the question" |
| q09 | single_fact | ✓✓✓ | ✗✗✗ | GraphRAG sent the right MDN page but not the chunk with the condition |
| q11 | multi_source | RRR | ✓✓✓ | GraphRAG named both sides (`json.loads`, `JSON.parse`) |
| q13 | multi_source | RRR | ✓✓✓ | both had both sites in their sources; RAG refused, GraphRAG answered with the facts |
| q14 | multi_source | ✓✓✓ | RRR | GraphRAG named one side (`http.HTTPStatus`): all 8 sources were Python pages |
| q16 | multi_source | ✓✓✓ | ✓✗✗ | GraphRAG left out the name `weakref.ref` in two rounds |
| q17, q19, q20, q22, q23 | multi_hop | ✗✗✗ | ✓✓✓ | see below |
| q21 | multi_hop | ✗✗✗ | ✓✗✗ | see below |
| q25 | listing | ✓✗✓ | ✓✓✓ | RAG's round-2 answer listed none of the primitives |

## Multi-hop: GraphRAG wins, 7.3 of 8 against 2 of 8

Each multi-hop question starts on one page and ends on another: a library page names an
exception and its base class, and the last step, what the base class is or when it is
raised, is on the base class's own entry (the built-in exceptions page,
`asyncio-future.html`, MDN's `AggregateError`). RAG finds the first page and stops there.
The question names the library page's subject, so that page's chunks take the first places
in search, and the chunk with the last step does not reach the 8 sources: in hybrid
search, the chunk defining `AttributeError` ranks 10th for q20, the one defining
`ValueError` 13th for q19. The answer then leaves the last step out, or fills it in from
the model's own knowledge and gets it wrong (q23: `BlockingIOError` instead of `OSError`).

GraphRAG gets the last step through two parts of graph retrieval:

- the walk goes from the exception to its base class through `INHERITS_FROM` edges, so the
  chain's relations reach the model as facts, each with the chunk that states it;
- the chunks that define the named classes and functions come first. A fact says what a
  thing raises or inherits from, never when it is raised, so this is how "AttributeError:
  Raised when an attribute reference or assignment fails" reaches the model.

For each multi-hop ask we looked up the nodes the walk started from, and whether the
sentence with the chain's last step was among the sources and cited:

| Id | Chain | Last step sent and cited | Correct |
|---|---|---|---|
| q17 | json.loads → JSONDecodeError → ValueError → Exception | 3 of 3 rounds | ✓✓✓ |
| q18 | create_task → Task → Future (not thread-safe) | 3 of 3 | ✓✓✓ |
| q19 | median → StatisticsError → ValueError (when raised) | 3 of 3 | ✓✓✓ |
| q20 | FrozenInstanceError → AttributeError (when raised) | 3 of 3 | ✓✓✓ |
| q21 | BrokenBarrierError → RuntimeError (when raised) | **1 of 3** | ✓✗✗ |
| q22 | wait_for → TimeoutError (what it is raised for) | 3 of 3 | ✓✓✓ |
| q23 | SSLWantReadError → SSLError → OSError (when raised) | 3 of 3 | ✓✓✓ |
| q24 | Promise.any → AggregateError → Error | 3 of 3 | ✓✓✓ |

Every correct answer cites the sentence with its last step, so all 22 correct answers in
the 3 rounds are supported by their citations at every step.

**How the score got here.** With the first version of these questions (only "when is the
built-in exception raised?"), GraphRAG got 4 of 8. They now ask for every step of the
chain. With that wording and the model's default temperature, two runs of the unchanged
system gave 7 of 8 and 4 of 8: the question model named different entities from run to
run, and when the base class's entry was not among the sources the answer stopped one
step short. Temperature 0 and the definition chunks made it 8, 7 and 7.

**A caveat.** A definition is fetched only for a class the question model names. For q20,
q22 and q23 it named the base class (`AttributeError`, `TimeoutError`, `OSError`) although
the question does not: it knows that `FrozenInstanceError` subclasses `AttributeError`.
So part of the gain comes from the model's own knowledge choosing where to start; the
facts in the answers still come from the cited pages.

**The remaining failure, q21.** Only in round 1 did the question model name `RuntimeError`.
In rounds 2 and 3 it named only `asyncio.Barrier` and `BrokenBarrierError`; the walk
reached `RuntimeError` through `INHERITS_FROM`, but no definition was fetched for it, and
the answer says where `RuntimeError` sits in the hierarchy but not when it is raised.
Fetching the definitions of the classes the walk reaches, not only of the named ones,
would cover it; not built.

## Multi-source: GraphRAG is ahead when it names both sides

The questions ask about Python and JavaScript at once. GraphRAG wins when the question
model names an entity on each side. For q11 (`json.loads`, `JSON.parse`) it sent chunks
from both sites in every round, while RAG's 8 sources were all MDN and DevDocs pages and
it refused. For q13 (`asyncio.gather`, `Promise.all`) both modes had chunks from both
sites; RAG refused in every round and GraphRAG answered, with the two functions' facts
before the sources. It loses when it names one side only: for q14 it found `http.HTTPStatus` and no entity for
"status 429", so all 8 sources were Python pages, MDN's status page never reached the
model, and it refused in every round.

## Single facts: RAG is a little better

GraphRAG gets q09 wrong in every round: it sent a chunk of the right MDN page, but not
the one that states the condition (explicit freshness information and a matching
Content-Location header), which RAG sent as source 4 in every round. The places went to
the chunks behind the facts about the names in the question. q04 (`subprocess.run`'s default
timeout) is refused by GraphRAG in every round and by RAG in 2 of 3. GraphRAG answered q01
right in every round, where RAG's answer twice did not name the type `str`.

## Recall@5, and what it does not show

Recall@5 is lower in GraphRAG mode, and that is expected: it looks at the first 5
sources, which in GraphRAG mode are the definitions and the chunks behind the facts,
chosen by the walk, not by closeness to the question. q26 (the pickle exceptions) was
answered right in every round with a Recall@5 miss.

Recall@5 also hides RAG's multi-hop failures. The spec counts a question when *an*
expected page is in the top 5, and the first page of a chain always is, so RAG scores
100% on multi-hop questions it gets wrong in every round. For q19 even the exceptions page
is in the top 5, through a chunk about other exceptions; the chunk with the answer ranks
13th. A recall counted on the chunks that hold the expected facts would show this.

## Cost and speed

| | RAG | GraphRAG |
|---|---|---|
| Answer-model calls for the 30 questions | 28 (2 refused before the model) | 58 (one more per question: naming its entities) |
| Input / output tokens per round | 92,567 / about 3,770 | about 109,000 / about 5,400 |
| Cost per round | $0.009 to $0.013 | $0.010 to $0.018 |
| One ask on an idle system (q01, q19) | 3.6 s, 3.3 s | 4.2 s, 4.7 s |

The cost per round varies with Qwen's prompt cache, which bills input it has seen before
at a lower price. GraphRAG uses about a fifth more input and took about a second longer
per ask: the extra model call that names the entities, then the walk.

## Caveats

- 3 rounds per mode. Even at temperature 0 the answers vary: in each mode only 9 to 11 of
  the 30 answers were word for word the same in all 3 rounds, and 2 to 3 questions per
  mode changed grade. With 8 multi-hop questions one question is 12.5 points.
- The judge's grades were checked by hand on 10 answers from round 1 of RAG, 5 graded
  wrong and 5 graded correct: the person agreed on all 10
  ([`round-1/rag-section-judge-check.md`](round-1/rag-section-judge-check.md)).
- A model call failing for a few minutes (no connection to Qwen) broke two runs of round
  2; both were run again, and only complete runs are counted.

## Decision

Both modes stay, chosen per question (`mode` of `POST /api/ask`, the toggle on the Ask
page). GraphRAG scores higher overall (25.7 against 20.3 of 30), almost all of it on
questions that chain facts across pages (7.3 against 2 of 8) and on comparisons across two
sites when it can name both sides. RAG stays the default: it is a little better on single
facts, about a second faster and cheaper, and it does not depend on the question model
naming the right entities or on what extraction put in the graph.
