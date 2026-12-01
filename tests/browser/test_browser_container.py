"""The browser fetcher against the real `browser` service, loading testsite pages.

Run with `uv run pytest -m browser` while `docker compose up` runs: the browser container
reaches the testsite by its service name. Not part of CI.
"""

from collections.abc import Iterator

import pytest

from docs_crawler.config import get_settings
from docs_crawler.crawler.browser_fetch import BrowserFetcher
from docs_crawler.processing.blocks import TableBlock
from docs_crawler.processing.clean import clean_html

pytestmark = pytest.mark.browser

PAGE = "http://testsite:8000/docs/10"  # as the browser container sees it
UA = "DocsCrawler/1.0 (+https://github.com/RaefKrayem/docs-crawler; browser test)"


@pytest.fixture
def browser() -> Iterator[BrowserFetcher]:
    url = get_settings().browser_url
    if url is None:
        pytest.fail("set BROWSER_URL (see .env.example) to run the browser tests")
    fetcher = BrowserFetcher(url, UA)
    yield fetcher
    fetcher.close()


def test_a_page_is_rendered_and_cleans_like_a_downloaded_one(browser: BrowserFetcher) -> None:
    answer = browser.fetch(PAGE, "main#content h1")

    assert (answer.status, answer.final_url) == (200, PAGE)
    assert answer.html is not None
    page = clean_html(answer.html, "testsite")
    assert page.title == "pathlib guide, part 10"
    assert any(isinstance(block, TableBlock) for block in page.blocks)
    assert answer.etag is None  # rendered pages are compared by content hash


def test_one_connection_serves_many_pages(browser: BrowserFetcher) -> None:
    titles = [
        clean_html(
            browser.fetch(f"http://testsite:8000/docs/{n}", "main h1").html or "", "testsite"
        ).title
        for n in (1, 2, 3)
    ]
    assert titles == ["json guide, part 1", "pathlib guide, part 2", "logging guide, part 3"]


def test_content_that_does_not_appear_in_time_is_a_timeout_to_retry() -> None:
    impatient = BrowserFetcher(get_settings().browser_url or "", UA, render_timeout_ms=1000)
    try:
        with pytest.raises(TimeoutError, match="did not appear"):
            impatient.fetch(PAGE, "div.does-not-exist")
    finally:
        impatient.close()


def test_an_error_page_is_returned_without_html(browser: BrowserFetcher) -> None:
    answer = browser.fetch("http://testsite:8000/docs/9999", "main h1")
    assert (answer.status, answer.html) == (404, None)


def test_an_unreachable_browser_is_a_connection_error() -> None:
    with pytest.raises(ConnectionError, match="cannot reach the browser"):
        BrowserFetcher("ws://127.0.0.1:1/", UA).fetch(PAGE, "main h1")


def test_the_same_fetcher_reconnects_after_losing_the_browser(browser: BrowserFetcher) -> None:
    browser.fetch(PAGE, "main h1")
    browser.close()  # what a lost connection leads to inside a worker

    assert browser.fetch(PAGE, "main h1").status == 200


def test_a_not_found_view_without_content_is_a_404(browser: BrowserFetcher) -> None:
    # The testsite's pages have <nav>; asking for an article that is not there, with the
    # nav as the "not found" view, behaves like a single-page app's own 404 page.
    answer = browser.fetch(PAGE, "div.no-such-article", not_found="nav")
    assert (answer.status, answer.html) == (404, None)


def test_content_wins_when_the_not_found_selector_also_matches(browser: BrowserFetcher) -> None:
    answer = browser.fetch(PAGE, "main#content h1", not_found="nav")
    assert answer.status == 200
    assert answer.html is not None
