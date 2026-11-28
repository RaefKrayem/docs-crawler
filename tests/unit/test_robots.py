from pathlib import Path

import pytest

from docs_crawler.crawler.robots import RobotsPolicy

FIXTURES = Path(__file__).parent.parent / "fixtures" / "robots"
UA = "DocsCrawler/0.1 (+https://github.com/RaefKrayem/docs-crawler; mailto:you@example.com)"
BLOCK_ALL = "User-agent: *\nDisallow: /\n"


def saved_policy(site: str) -> RobotsPolicy:
    return RobotsPolicy.from_response(200, (FIXTURES / f"{site}.txt").read_text(encoding="utf-8"))


# --- Saved robots.txt files of the three sites ---


@pytest.mark.parametrize(
    ("site", "url", "allowed"),
    [
        pytest.param("mdn", "https://developer.mozilla.org/en-US/docs/Web", True, id="mdn-docs"),
        pytest.param(
            "mdn",
            "https://developer.mozilla.org/en-US/docs/x/files/a.png",
            False,
            id="mdn-wildcard-files",
        ),
        pytest.param("mdn", "https://developer.mozilla.org/api/v1/search", False, id="mdn-api"),
        pytest.param(
            "python_docs", "https://docs.python.org/3/library/json.html", True, id="python-3"
        ),
        pytest.param(
            "python_docs",
            "https://docs.python.org/3.9/library/json.html",
            False,
            id="python-old-version",
        ),
        pytest.param(
            "python_docs", "https://docs.python.org/dev/library/json.html", False, id="python-dev"
        ),
        pytest.param("devdocs", "https://devdocs.io/settings", False, id="devdocs-settings"),
        pytest.param(
            "devdocs", "https://devdocs.io/python~3.15/library/json", True, id="devdocs-docs"
        ),
    ],
)
def test_saved_robots_rules(site: str, url: str, allowed: bool) -> None:
    assert saved_policy(site).allows(url, UA) is allowed


@pytest.mark.parametrize("site", ["mdn", "python_docs", "devdocs"])
def test_saved_robots_files_set_no_crawl_delay(site: str) -> None:
    assert saved_policy(site).crawl_delay(UA) is None


# --- Rules for our User-Agent ---


def test_group_for_our_crawler_wins_over_the_wildcard_group() -> None:
    policy = RobotsPolicy.from_response(
        200, "User-agent: DocsCrawler\nDisallow: /private/\n\nUser-agent: *\nDisallow: /\n"
    )
    assert policy.allows("https://site.org/docs/a", UA)
    assert not policy.allows("https://site.org/private/a", UA)


def test_crawl_delay_is_read() -> None:
    assert RobotsPolicy.from_response(200, "User-agent: *\nCrawl-delay: 3\n").crawl_delay(UA) == 3


def test_empty_robots_file_allows_everything() -> None:
    assert RobotsPolicy.from_response(200, "").allows("https://site.org/a", UA)


# --- When robots.txt cannot be read ---


@pytest.mark.parametrize("status", [404, 401, 403, 410])
def test_missing_robots_file_allows_everything(status: int) -> None:
    policy = RobotsPolicy.from_response(status, BLOCK_ALL)  # the body of an error page is ignored
    assert policy.allows("https://site.org/a", UA)
    assert policy.crawl_delay(UA) is None


@pytest.mark.parametrize(
    "status",
    [
        pytest.param(500, id="500"),
        pytest.param(503, id="503"),
        pytest.param(429, id="429-slow-down"),
        pytest.param(301, id="unfollowed-redirect"),
        pytest.param(None, id="no-answer"),
    ],
)
def test_unreachable_robots_file_disallows_everything(status: int | None) -> None:
    policy = RobotsPolicy.from_response(status, "")
    assert not policy.allows("https://site.org/a", UA)
    assert policy.crawl_delay(UA) is None
