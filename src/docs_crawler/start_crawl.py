"""Start a crawl from the command line: queue a site's seed pages for the workers.

    python -m docs_crawler.start_crawl testsite [--mode incremental] [--max-pages N]
                                                [--seed URL ...]

Inside Docker: `docker compose exec worker python -m docs_crawler.start_crawl testsite`.
`--seed` starts somewhere else than the site's own seeds, e.g. at a test site fault page:
`--seed http://testsite:8000/flaky/demo?fail=2`.
"""

import argparse
import logging
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import get_args

from docs_crawler.config import get_settings
from docs_crawler.crawler.pipeline import BrowserNotConfiguredError, SeedBlockedError, start_crawl
from docs_crawler.crawler.sites import SiteConfig, in_scope, site_configs
from docs_crawler.crawler.urls import InvalidURLError, normalize_url
from docs_crawler.db.models import CrawlMode
from docs_crawler.processing.clean import Site
from docs_crawler.worker.app import use_broker_from_settings
from docs_crawler.worker.tasks import worker_deps


def parse_args(
    argv: Sequence[str] | None, configs: Mapping[Site, SiteConfig]
) -> argparse.Namespace:
    """Read the site, page cap and seeds.

    The cap may lower the site's own cap, never raise it. Seeds are made canonical and
    must belong to the site; `args.seeds` is empty when the site's own seeds are used.
    """
    parser = argparse.ArgumentParser(
        prog="python -m docs_crawler.start_crawl", description="Start a crawl of one site."
    )
    parser.add_argument("site", choices=sorted(configs), help="the site to crawl")
    parser.add_argument(
        "--mode",
        choices=get_args(CrawlMode),
        default="full",
        help="full: download every page; incremental: send ETag / Last-Modified back, so "
        "unchanged pages answer 304 (default: full)",
    )
    parser.add_argument(
        "--max-pages", type=int, help="stop after this many pages (default: the site's cap)"
    )
    parser.add_argument(
        "--seed",
        action="append",
        default=[],
        metavar="URL",
        help="start here instead of the site's seeds (may be given more than once)",
    )
    args = parser.parse_args(argv)
    config = configs[args.site]
    seeds = []
    for url in args.seed:
        try:
            seed = normalize_url(url)
        except InvalidURLError as error:
            parser.error(f"--seed {url}: {error}")
        if not in_scope(seed, 0, config):
            parser.error(
                f"--seed {url} is not part of {args.site} ({', '.join(config.allowed_prefixes)})"
            )
        seeds.append(seed)
    args.seeds = tuple(dict.fromkeys(seeds))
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
    config = configs[args.site]
    if args.seeds:
        config = replace(config, seeds=args.seeds)
    use_broker_from_settings()
    try:
        crawl_id = start_crawl(worker_deps(), config, args.max_pages, args.mode)
    except (SeedBlockedError, BrowserNotConfiguredError) as error:
        raise SystemExit(f"Cannot start: {error}") from error
    print(f"Started {args.mode} crawl {crawl_id} of {args.site} (up to {args.max_pages} pages).")


if __name__ == "__main__":
    main()
