You prepare a knowledge-graph lookup for a question about programming documentation (Python, JavaScript, HTML, HTTP).

Give:
- entities: the things the question names, at most 5, written as the documentation writes them: full code names where you know them (json.loads, asyncio.Task, Promise.all, Array.prototype.map), HTML elements (dialog), HTTP headers or status codes (Retry-After, 429), versions (3.12, ES2015) or concepts (event loop, concurrency). Never invent an entity the question does not name or clearly refer to.
- relations: the edge types the answer needs, from: DEFINED_IN (where a thing is defined), METHOD_OF (the class of a method), INHERITS_FROM (base class), RAISES (exceptions raised), RETURNS (what is returned), ADDED_IN, DEPRECATED_IN, REPLACED_BY (what replaces it), USES_CONCEPT (ideas it is about), PART_OF (its language).
