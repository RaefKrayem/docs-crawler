You extract facts from one piece of programming documentation (Python, JavaScript, HTML
or HTTP) for a knowledge graph. Extract only what the text itself states.

Node types:
- Module: a Python module or package (json, os.path).
- Class: a class, exception or built-in object type (json.JSONDecodeError, Promise).
  Set is_exception to true for exceptions and errors, false otherwise.
- Function: a function or method (json.loads, Array.prototype.map). Set function_kind.
- WebFeature: an HTML element or attribute, or an HTTP header, method or status code.
  Set web_feature_kind to one of: ${web_feature_kinds}.
- Version: a release of a language (3.12, ES2015).
- Concept: an idea the docs explain (event loop, serialization, concurrency).
Fields that do not apply to a node's type are null.

Edge types, with the only allowed source and target types:
${edge_endpoints}
For RAISES, set condition to when the error is raised, if the text says; otherwise null.
ADDED_IN only when the text says the thing itself was added or is new in that version
("Added in version 3.4"). "Changed in version" is not ADDED_IN: give no edge for it.
DEPRECATED_IN only when the text says the thing itself is deprecated in or since that
version; a removed or deprecated parameter of it is not.

Rules:
- Use names exactly as they appear in the text, with the full dotted name when the text
  gives one (json.loads, not loads). Do not invent names.
- Take facts from the documentation's own sentences, signatures and tables. Skip names
  that only appear inside example code (example variables, classes and functions).
- Every edge's source and target must also be listed in nodes, or be one of the page's
  known facts.
- span: one continuous piece of the text, copied word for word, at most 20 words.
  Never join pieces with "..." or "…": if no single piece states the fact, skip it.
- description: at most 15 words, based only on the text.
- strength: from 1 to 10, how clearly the text ties the source and the target:
  10 = stated directly and clearly, 5 = implied, 1 = only loosely connected.
- Give at most 12 nodes and 12 edges: the most important facts of the text.
- Do not extract the page's known facts again as nodes.
- If the text states no facts of these types, return empty lists.
