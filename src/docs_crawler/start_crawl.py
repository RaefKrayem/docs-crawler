"""Start a crawl from the command line: queue a site's seed pages for the workers.

    python -m docs_crawler.start_crawl testsite [--max-pages N]

Inside Docker: `docker compose exec worker python -m docs_crawler.start_crawl testsite`.
"""

import argparse
import logging
from collections.abc import Mapping, Sequence

from docs_crawler.config import get_settings
from docs_crawler.crawler.pipeline import start_crawl
from docs_crawler.crawler.sites import SiteConfig, site_configs
from docs_crawler.processing.clean import Site
from docs_crawler.worker.app import use_broker_from_settings
from docs_crawler.worker.tasks import worker_deps


def parse_args(
    argv: Sequence[str] | None, configs: Mapping[Site, SiteConfig]
) -> argparse.Namespace:
    """Read the site and page cap; the cap may lower the site's own cap, never raise it."""
    parser = argparse.ArgumentParser(
        prog="python -m docs_crawler.start_crawl", description="Start a crawl of one site."
    )
    parser.add_argument("site", choices=sorted(configs), help="the site to crawl")
    parser.add_argument(
        "--max-pages", type=int, help="stop after this many pages (default: the site's cap)"
    )
    args = parser.parse_args(argv)
    site_cap = configs[args.site].max_pages
    if args.max_pages is None:
        args.max_pages = site_cap
    elif not 1 <= args.max_pages <= site_cap:
        parser.error(f"--max-pages must be between 1 and {site_cap} for {args.site}")
    return args


def main(argv: Sequence[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    settings = get_settings()
    configs = site_configs(settings.testsite_url, settings.testsite_requests_per_second)
    args = parse_args(argv, configs)
    use_broker_from_settings()
    crawl_id = start_crawl(worker_deps(), configs[args.site], args.max_pages)
    print(f"Started crawl {crawl_id} of {args.site} (up to {args.max_pages} pages).")


if __name__ == "__main__":
    main()
