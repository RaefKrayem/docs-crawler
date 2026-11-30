"""Send a dead letter back to the queue: an admin's retry of a URL that kept failing.

    python -m docs_crawler.retry_dead_letter <id>

Inside Docker: `docker compose exec worker python -m docs_crawler.retry_dead_letter 3`.
The ids are in the `dead_letters` table.
"""

import argparse
import logging
from collections.abc import Sequence

from docs_crawler.crawler.pipeline import DeadLetterRetryError, retry_dead_letter
from docs_crawler.worker.app import use_broker_from_settings
from docs_crawler.worker.tasks import worker_deps


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m docs_crawler.retry_dead_letter",
        description="Send a dead letter's URL back to the queue for a fresh set of attempts.",
    )
    parser.add_argument("dead_letter_id", type=int, help="the id in the dead_letters table")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = parse_args(argv)
    use_broker_from_settings()
    try:
        job = retry_dead_letter(worker_deps(), args.dead_letter_id)
    except DeadLetterRetryError as error:
        raise SystemExit(f"Cannot retry: {error}") from error
    print(f"Sent {job.url} back to crawl {job.crawl_id}.")


if __name__ == "__main__":
    main()
