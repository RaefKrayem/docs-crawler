"""What each site's crawl covers: where it starts, which URLs belong to it, and its limits.

Only the testsite is configured for now; the real sites are added once robots.txt checks
and the shared rate limit are in place.
"""

from dataclasses import dataclass

from docs_crawler.crawler.urls import normalize_url
from docs_crawler.processing.clean import Site

# 600 pages linked one after the other by "next" are 600 levels deep, so the depth limit
# only stops runaway chains; the page cap is what bounds a crawl.
TESTSITE_MAX_PAGES = 1000
TESTSITE_MAX_DEPTH = 1000
# One request at a time per site: with burst 1, the rate is a hard ceiling at every moment.
DEFAULT_BURST = 1


@dataclass(frozen=True)
class SiteConfig:
    """One site's crawl settings. All URLs are canonical (see `normalize_url`)."""

    site: Site
    seeds: tuple[str, ...]  # where a crawl starts, at depth 0
    # A URL belongs to the crawl if it starts with one of these. Each ends with "/", so
    # ".../docs/" never matches ".../docsearch" or another host like "docs.evil.com".
    allowed_prefixes: tuple[str, ...]
    max_pages: int
    max_depth: int
    # Shared by all workers together (see ratelimit.py): the site never sees more than
    # `requests_per_second`, after an initial `burst` of back-to-back requests.
    requests_per_second: float
    burst: int = DEFAULT_BURST
    # Also follow each page's "next" link: the pagination of a site like the Python docs.
    follow_next: bool = False

    def __post_init__(self) -> None:
        if not self.seeds or not self.allowed_prefixes:
            raise ValueError(f"{self.site}: needs at least one seed and one allowed prefix")
        if self.max_pages < 1 or self.max_depth < 0:
            raise ValueError(f"{self.site}: max_pages must be >= 1 and max_depth >= 0")
        if self.requests_per_second <= 0 or self.burst < 1:
            raise ValueError(f"{self.site}: requests_per_second must be > 0 and burst >= 1")
        for prefix in self.allowed_prefixes:
            if prefix != normalize_url(prefix) or not prefix.endswith("/"):
                raise ValueError(f"{self.site}: prefix {prefix!r} must be canonical, ending in /")
        for seed in self.seeds:
            if not in_scope(seed, 0, self):
                raise ValueError(f"{self.site}: seed {seed!r} is outside the allowed prefixes")


def in_scope(url: str, depth: int, config: SiteConfig) -> bool:
    """Return True if the canonical `url`, found `depth` links away from a seed, is crawled."""
    return depth <= config.max_depth and url.startswith(config.allowed_prefixes)


def site_configs(testsite_url: str, testsite_requests_per_second: float) -> dict[Site, SiteConfig]:
    """Return the config of every site that can be crawled, keyed by site.

    `testsite_url` is where the testsite runs (TESTSITE_URL): a different host inside
    Docker than on the developer's PC. Its speed comes from TESTSITE_REQUESTS_PER_SECOND.
    """
    base = testsite_url.rstrip("/")
    return {
        "testsite": SiteConfig(
            site="testsite",
            seeds=(normalize_url(f"{base}/docs/1"),),
            # The whole testsite, so demos can start at /flaky/..., /editable/... and
            # the like; a normal crawl only reaches what /docs/1 links to.
            allowed_prefixes=(normalize_url(f"{base}/"),),
            max_pages=TESTSITE_MAX_PAGES,
            max_depth=TESTSITE_MAX_DEPTH,
            requests_per_second=testsite_requests_per_second,
        ),
    }
