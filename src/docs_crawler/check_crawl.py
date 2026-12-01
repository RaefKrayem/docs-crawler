"""Check finished crawls for politeness and data quality: one report per crawl.

    python -m docs_crawler.check_crawl <crawl id> [<crawl id> ...]

For each crawl: its counts, every fetched URL checked against the site's robots.txt
(there must be no violations), the busiest second and the smallest gap between two
requests (the rate limit), and why documents were rejected, if any were.
"""

import argparse
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime
from itertools import pairwise

from sqlalchemy import func, select

from docs_crawler.config import get_settings
from docs_crawler.db.models import Crawl, DeadLetter, Fetch, Page, RejectedDocument
from docs_crawler.worker.tasks import is_site, worker_deps


def robots_violations(urls: Iterable[str], allows: Callable[[str], bool]) -> list[str]:
    """Return the fetched URLs robots.txt does not allow."""
    return [url for url in urls if not allows(url)]


def busiest_second(times: Sequence[datetime]) -> int:
    """The most requests sent within one clock second (0 for no requests)."""
    per_second = Counter(time.replace(microsecond=0) for time in times)
    return max(per_second.values(), default=0)


def smallest_gap(times: Sequence[datetime]) -> float | None:
    """The shortest time in seconds between two requests, or None for fewer than two."""
    ordered = sorted(times)
    gaps = [(later - earlier).total_seconds() for earlier, later in pairwise(ordered)]
    return min(gaps, default=None)


def report(crawl_id: int) -> list[str]:
    """The report lines for one crawl."""
    deps = worker_deps()
    user_agent = get_settings().crawler_user_agent
    with deps.session_factory() as session:
        crawl = session.get(Crawl, crawl_id)
        if crawl is None:
            return [f"crawl {crawl_id}: no such crawl"]
        fetched = session.execute(
            select(Page.url, Fetch.fetched_at)
            .join(Page, Page.id == Fetch.page_id)
            .where(Fetch.crawl_id == crawl_id)
        ).all()
        rejected = session.execute(
            select(RejectedDocument.reason, func.count())
            .where(RejectedDocument.crawl_id == crawl_id)
            .group_by(RejectedDocument.reason)
        ).all()
        dead_letters = session.execute(
            select(func.count()).select_from(DeadLetter).where(DeadLetter.crawl_id == crawl_id)
        ).scalar_one()

    if not is_site(crawl.site) or crawl.site not in deps.configs:
        return [f"crawl {crawl_id}: site {crawl.site!r} is not configured"]
    config = deps.configs[crawl.site]
    times = [time for _, time in fetched]
    violations = robots_violations(
        (url for url, _ in fetched),
        lambda url: deps.robots.policy(url, config).allows(url, user_agent),
    )
    gap = smallest_gap(times)
    lines = [
        f"crawl {crawl.id} ({crawl.site}, {crawl.mode}): {crawl.status}, "
        f"queued {crawl.pages_queued}, fetched {crawl.pages_fetched}, "
        f"failed {crawl.pages_failed}, dead letters {dead_letters}",
        f"  robots.txt violations: {len(violations)} of {len(fetched)} fetched URLs",
        *(f"    {url}" for url in violations),
        f"  rate: at most {busiest_second(times)} request(s) in one second; "
        f"smallest gap {'-' if gap is None else f'{gap:.2f} s'} "
        f"(limit {config.requests_per_second}/s)",
        f"  rejected documents: {sum(count for _, count in rejected)}",
        *(f"    {count} x {reason}" for reason, count in rejected),
    ]
    return lines


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m docs_crawler.check_crawl",
        description="Check crawls for robots.txt violations, the request rate and rejects.",
    )
    parser.add_argument("crawl_ids", type=int, nargs="+", metavar="crawl_id")
    args = parser.parse_args(argv)
    for crawl_id in args.crawl_ids:
        print("\n".join(report(crawl_id)))


if __name__ == "__main__":
    main()
