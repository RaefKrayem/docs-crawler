"""What each site's crawl covers: where it starts, which URLs belong to it, and its limits.

The real sites were checked on 2026-11-30 (robots.txt, page structure): see
docs/compliance.md. Every real site gets at most one request per second, shared by all
workers, and a page cap that keeps a crawl to a sample of the site.
"""

from dataclasses import dataclass
from typing import Literal

from docs_crawler.crawler.urls import normalize_url
from docs_crawler.processing.clean import Site

# 600 pages linked one after the other by "next" are 600 levels deep, so the depth limit
# only stops runaway chains; the page cap is what bounds a crawl.
TESTSITE_MAX_PAGES = 1000
TESTSITE_MAX_DEPTH = 1000
# Real sites: one request per second at most, all workers together.
REAL_SITE_REQUESTS_PER_SECOND = 1.0

# Site A, static HTML: three reference sections of MDN.
MDN_DOCS = "https://developer.mozilla.org/en-US/docs/Web/"
MDN_SECTIONS = ("JavaScript", "HTML", "HTTP")
MDN_MAX_PAGES = 300
MDN_MAX_DEPTH = 10  # each section's reference pages are a few links from its index

# Site C, paginated: the Python docs of the current version. Every page links to the next
# one ("Next" in the page head), about 560 pages in all, so the chain is deep.
PYTHON_DOCS = "https://docs.python.org/3/"
PYTHON_DOCS_MAX_PAGES = 800
PYTHON_DOCS_MAX_DEPTH = 1000

# Site B, JavaScript-rendered: DevDocs' copies of the Python and JavaScript docs. Its raw
# HTML only says "DevDocs requires JavaScript to run", so it goes through the browser,
# and more slowly: a page is heavier to render than to download.
DEVDOCS = "https://devdocs.io/"
DEVDOCS_DOCS = ("python~3.15", "javascript")
DEVDOCS_MAX_PAGES = 250
DEVDOCS_MAX_DEPTH = 10
DEVDOCS_REQUESTS_PER_SECOND = 1 / 3
DEVDOCS_RENDERED = "div._page h1"  # the article has its title: the page is rendered
DEVDOCS_NOT_FOUND = "._error"  # "Page not found. It may be missing from the source ..."

Render = Literal["http", "browser"]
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
    # "browser" loads pages in the shared browser and waits for `wait_for` (a CSS
    # selector) to appear; only sites that need JavaScript use it.
    render: Render = "http"
    wait_for: str | None = None
    # A JavaScript site's own "page not found" view (it answers 200 for any address).
    not_found: str | None = None

    def __post_init__(self) -> None:
        if not self.seeds or not self.allowed_prefixes:
            raise ValueError(f"{self.site}: needs at least one seed and one allowed prefix")
        if self.max_pages < 1 or self.max_depth < 0:
            raise ValueError(f"{self.site}: max_pages must be >= 1 and max_depth >= 0")
        if self.requests_per_second <= 0 or self.burst < 1:
            raise ValueError(f"{self.site}: requests_per_second must be > 0 and burst >= 1")
        if self.render == "browser" and not self.wait_for:
            raise ValueError(f"{self.site}: a browser site needs wait_for")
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
        "mdn": SiteConfig(
            site="mdn",
            seeds=tuple(normalize_url(f"{MDN_DOCS}{name}/Reference") for name in MDN_SECTIONS),
            allowed_prefixes=tuple(f"{MDN_DOCS}{name}/" for name in MDN_SECTIONS),
            max_pages=MDN_MAX_PAGES,
            max_depth=MDN_MAX_DEPTH,
            requests_per_second=REAL_SITE_REQUESTS_PER_SECOND,
        ),
        "python_docs": SiteConfig(
            site="python_docs",
            seeds=(PYTHON_DOCS,),
            allowed_prefixes=(PYTHON_DOCS,),
            max_pages=PYTHON_DOCS_MAX_PAGES,
            max_depth=PYTHON_DOCS_MAX_DEPTH,
            requests_per_second=REAL_SITE_REQUESTS_PER_SECOND,
            follow_next=True,
        ),
        "devdocs": SiteConfig(
            site="devdocs",
            seeds=tuple(f"{DEVDOCS}{doc}/" for doc in DEVDOCS_DOCS),
            allowed_prefixes=tuple(f"{DEVDOCS}{doc}/" for doc in DEVDOCS_DOCS),
            max_pages=DEVDOCS_MAX_PAGES,
            max_depth=DEVDOCS_MAX_DEPTH,
            requests_per_second=DEVDOCS_REQUESTS_PER_SECOND,
            render="browser",
            wait_for=DEVDOCS_RENDERED,
            not_found=DEVDOCS_NOT_FOUND,
        ),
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
