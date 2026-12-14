# Prompt templates

Every prompt the system sends to a model, one file each. The code loads them with
`load_prompt(name, **values)` (`__init__.py`), which fills each `${placeholder}`.

| File | Used by | Placeholders |
|---|---|---|
| `extract.v1.md` | graph extraction, one call per chunk (`graph/prompt.py`) | `${edge_endpoints}`, `${web_feature_kinds}`: from `graph/ontology.py` |
| `graph-question.v1.md` | GraphRAG: names the entities and relations of a question (`graph/retrieval.py`) | none |
| `answer.v1.md` | cited answers, RAG mode (`rag/answer.py`) | `${max_quote_words}`: the limit the citation check also applies |
| `answer-graph-rules.v1.md` | added after `answer.v1.md` in GraphRAG mode (`rag/answer.py`) | none |
| `judge.v1.md` | the evaluation's judge: grades an answer against the expected one (`rag/evaluation.py`) | none |

The user message (the sources, the facts, the question) is built in code next to each
prompt, since it is data, not instructions.

**Changing a prompt:** write the new text to a new version (`answer.v2.md`), point the code
at it, and run the evaluation again (`python -m docs_crawler.evaluate`), so every result
in `eval/results/` is tied to the prompts that produced it.
