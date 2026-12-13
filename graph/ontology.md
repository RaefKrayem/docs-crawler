# Knowledge graph ontology (Phase 2, Track 1)

The rule book for the knowledge graph built from the crawled documentation (Python docs,
DevDocs Python and JavaScript, MDN JavaScript, HTML and HTTP). Extraction may only use the
node and edge types below; a free-form type is rejected and logged.

## Node types (7)

| Node type | What it is | Same entity when (identity key) | Properties |
|---|---|---|---|
| **Language** | A language or web standard: Python, JavaScript, HTML, HTTP | same lowercase name: `python`, `javascript`, `html`, `http` | `name` |
| **Module** | A Python module or package (`json`, `os.path`) | same language and full dotted name: `python:os.path` | `name` |
| **Class** | A class, exception or built-in object type (`json.JSONDecodeError`, `ValueError`, JavaScript `Promise`) | same language and full name: `python:json.JSONDecodeError`, `javascript:Promise` | `name`, `is_exception` (true / false) |
| **Function** | A function or method (`json.loads`, `asyncio.gather`, `Promise.all`, `Array.prototype.map`) | same language and full name: `python:json.loads`, `javascript:Array.prototype.map` | `name`, `kind` (`function` / `method`) |
| **WebFeature** | An HTML element or attribute, or an HTTP header, method or status code (`<dialog>`, `Retry-After`, `429`) | same feature kind and normalized name: `html_element:dialog`, `http_header:retry-after` | `name`, `kind` (`html_element` / `html_attribute` / `http_header` / `http_method` / `http_status`) |
| **Version** | A release of a language (`3.12`, `ES2015`) | same language and normalized number: `python:3.12`, `javascript:ES2015` | `number` |
| **Concept** | An idea the docs explain, shared across languages (`event loop`, `serialization`, `concurrency`) | same normalized name: `concept:event loop` | `name` |

### Name normalization (applied before comparing keys)

- Trim spaces and backticks; drop a trailing `()`: `json.loads()` → `json.loads`.
- Python: drop the `builtins.` prefix: `builtins.ValueError` → `ValueError`.
- JavaScript: keep MDN's full name, including `prototype` for instance methods
  (`Array.prototype.map`). `Array.map` and `map()` are kept as aliases, not as keys.
- Versions: keep major.minor for Python (`Python 3.12.1`, `version 3.12` → `3.12`); for
  JavaScript use the ECMAScript year (`ES6` → `ES2015`, `ES7` → `ES2016`).
- HTML element names and HTTP header names are lowercased (`<Dialog>` → `dialog`,
  `Retry-After` → `retry-after`); the name as written is kept as an alias.
- Concepts: lowercase, singular, single spaces (`Event Loops` → `event loop`).
- Python and JavaScript names keep their case: `Promise` and `promise` are different.

### Merge rules (entity resolution)

1. **Exact key**: two mentions with the same type and the same identity key are one node.
2. **Short name on its own page**: a short name (`loads`) found on a page whose module is
   `json` merges with `python:json.loads` when exactly one Function or Class of the same
   type in that module has that short name. A page with no `module` site field
   (`asyncio-task.html`, the howtos, DevDocs) uses the modules its chunk names instead
   (`asyncio.create_task` names `asyncio`). The merge is per chunk, not per node (`open` on
   the `os` page is `os.open`, elsewhere the built-in), and Python built-in names are never
   merged. Merges by this looser rule are part of the hand check.

Every name that differs from the key, as written in the docs, is kept as an alias
(`kg_alias`). The merge log records which rule merged each name.

## Edge types (10)

| Edge type | From | To | Properties | Example |
|---|---|---|---|---|
| **DEFINED_IN** | Class, Function, Module | Module | — | `json.loads` → `json`; `os.path` → `os` |
| **METHOD_OF** | Function | Class | — | `Array.prototype.map` → `Array` |
| **INHERITS_FROM** | Class | Class | — | `json.JSONDecodeError` → `ValueError` |
| **RAISES** | Function, Class | Class (an exception) | `condition`: short text, optional | `json.loads` → `json.JSONDecodeError` (`condition`: "the data is not valid JSON") |
| **RETURNS** | Function | Class | — | `asyncio.create_task` → `asyncio.Task` |
| **ADDED_IN** | Module, Class, Function | Version | — | `tomllib` → `python:3.11` |
| **DEPRECATED_IN** | Module, Class, Function | Version | — | `datetime.datetime.utcnow` → `python:3.12` |
| **REPLACED_BY** | Module, Class, Function, WebFeature | same types, same language | — | `datetime.datetime.utcnow` → `datetime.datetime.now` |
| **USES_CONCEPT** | Module, Class, Function, WebFeature | Concept | — | `asyncio.gather` → `concurrency`; `Promise.all` → `concurrency` |
| **PART_OF** | Module, Class, WebFeature, Version | Language | — | `json` → `python`; `Promise` → `javascript`; `retry-after` → `http` |

Rules every edge must follow:

- Source and target types must match the table; anything else is rejected.
- No edge from a node to itself.
- **REPLACED_BY** stays inside one language.
- **PART_OF** is made by code from the node's key, never by the LLM. It is only added to
  top-level nodes (a module with no parent, a JavaScript global object, a web feature, a
  version), so the graph is not flooded with one edge per node.
- Graph walks never pass **through** a Language node: it links almost everything, so a
  walk through it would reach the whole graph in two hops.
- Cross-language links go through a shared **Concept**: `asyncio.gather` → `concurrency` ←
  `Promise.all`. There is no direct "equivalent to" edge, because the docs of one language
  never mention the other, so such an edge could not cite a supporting sentence.

## Where each fact comes from

| Source | Facts | Why |
|---|---|---|
| **Phase 1 site fields** (code, no LLM) | Python docs `module` → a Module node; `docs_version` and DevDocs `doc_version` → a Version node; the site, DevDocs `doc_slug` and MDN `section` (`Web/JavaScript/…`, `Web/HTML/…`, `Web/HTTP/…`) → a Language node; all PART_OF edges | Already extracted by HTML selectors in Phase 1; the spec says to reuse them instead of asking the LLM |
| **LLM** (one queued job per chunk) | Class, Function, WebFeature and Concept nodes, Modules and Versions mentioned in the text, and every edge type except PART_OF | These facts are written in sentences ("Raises `JSONDecodeError` if…", "Added in version 3.12", "Use `X` instead") |

The LLM receives the page's site fields as known facts, so it does not extract them again.
It does not get a list of the Concept names found so far: that list would grow during the
run, make every prompt different (so Qwen's prompt cache could not be used) and longer.
Concept names are normalized instead (lowercase, singular), and entity resolution merges
what is left.

Only `section` chunks are extracted, and Python's index pages (`genindex-*`,
`py-modindex`) are skipped: they are lists of links, with no sentences to take facts from.

## LLM output format

The LLM answers with JSON in this shape (a JSON schema built from Pydantic, with the node
and edge types as fixed enums):

```json
{
  "nodes": [
    {"type": "Function", "name": "json.loads", "props": {"kind": "function"},
     "description": "Parses a JSON string into a Python object.",
     "span": "json.loads(s, *, cls=None, ...)"}
  ],
  "edges": [
    {"type": "RAISES", "from": "json.loads", "from_type": "Function",
     "to": "json.JSONDecodeError", "to_type": "Class",
     "props": {"condition": "the data being deserialized is not a valid JSON document"},
     "description": "json.loads raises JSONDecodeError when its input is not valid JSON.",
     "strength": 10,
     "span": "If the data being deserialized is not a valid JSON document, a JSONDecodeError will be raised."}
  ]
}
```

Besides its type and name, every node has a one-sentence `description` of what the chunk
says about it, and every edge a `description` of how the chunk links the two ends and a
`strength` from 1 to 10 (10 = the text ties them clearly and directly, 1 = only loosely).
The strength is the LLM's own judgement, so answers show it as the fact's confidence instead
of presenting the fact as certain.

A response is rejected (and logged with the reason) when it is not valid JSON for the
schema, uses a type not listed here, breaks a source / target rule, has a `strength`
outside 1-10, or has a `span` that does not appear in the chunk text (compared after collapsing whitespace).

Every node and edge stores its provenance in `kg_evidence`: chunk, document version, source
URL and the supporting `span`.

## Example multi-hop questions

These show the walks the graph is built for. Each fact must be checked against the crawled
pages before the question goes into `eval/questions.json`.

1. **"What is the base class of the exception that `json.loads` raises?"**
   `json.loads` —RAISES→ `json.JSONDecodeError` —INHERITS_FROM→ `ValueError` (2 hops).
2. **"Which class does the object returned by `asyncio.create_task` inherit from?"**
   `asyncio.create_task` —RETURNS→ `asyncio.Task` —INHERITS_FROM→ `asyncio.Future` (2 hops).
3. **"Which JavaScript function plays the role of Python's `asyncio.gather`?"**
   `asyncio.gather` —USES_CONCEPT→ `concurrency` ←USES_CONCEPT— `Promise.all` (2 hops,
   across two sites).
