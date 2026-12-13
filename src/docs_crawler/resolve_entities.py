"""Run entity resolution over the whole knowledge graph (merge rules, graph/ontology.md).

    python -m docs_crawler.resolve_entities

Inside Docker: `docker compose exec api python -m docs_crawler.resolve_entities`, after an
extraction run has finished. Running it twice is safe: the second run moves nothing.
"""

import logging

from docs_crawler.config import get_settings
from docs_crawler.db.session import create_db_engine, create_session_factory
from docs_crawler.graph.resolution import log_rule_one, resolve_short_names


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    settings = get_settings()
    with create_session_factory(create_db_engine(settings.database_url)).begin() as session:
        result = resolve_short_names(session)
        logged = log_rule_one(session)
    print(
        f"Rule 2: moved {result.moved} short-name mentions (and {result.edges_moved} edge "
        f"proofs) to their full-name nodes; left {result.ambiguous} ambiguous ones; deleted "
        f"{result.nodes_deleted} short-name nodes no chunk mentions any more.\n"
        f"Rule 1: logged {logged} names joined to a node by their key."
    )


if __name__ == "__main__":
    main()
