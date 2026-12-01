"""Fetching a page that only exists after its JavaScript ran: through the shared browser.

Only sites configured with render="browser" use this (DevDocs). The browser runs in its
own container (`playwright run-server`), shared by all workers: one browser for the whole
crawler instead of one per worker. Each worker process connects once and keeps one
browser context, so the site's scripts are cached from page to page.

Images, fonts, media and stylesheets are never loaded: the content only needs the page's
DOM, and each file skipped is a request the site does not have to serve.
"""

from contextlib import suppress
from datetime import UTC, datetime
from typing import Final

from playwright.sync_api import Browser, BrowserContext, Playwright, Route, sync_playwright
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from docs_crawler.crawler.fetch import FetchResult
from docs_crawler.crawler.urls import normalize_url

BLOCKED_RESOURCES: Final = frozenset({"image", "font", "media", "stylesheet"})
CONNECT_TIMEOUT_MS: Final = 30_000
NAVIGATION_TIMEOUT_MS: Final = 30_000
# The first page of a doc set also loads the set's index, so rendering can take a while.
RENDER_TIMEOUT_MS: Final = 30_000
NOT_FOUND: Final = 404


def should_block(resource_type: str) -> bool:
    return resource_type in BLOCKED_RESOURCES


def _block_or_continue(route: Route) -> None:
    if should_block(route.request.resource_type):
        route.abort()
    else:
        route.continue_()


class BrowserFetcher:
    """Loads pages in the shared browser; connects on first use, again after a restart."""

    def __init__(
        self, browser_url: str, user_agent: str, render_timeout_ms: int = RENDER_TIMEOUT_MS
    ) -> None:
        self._browser_url = browser_url
        self._user_agent = user_agent
        self._render_timeout_ms = render_timeout_ms
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None

    def fetch(self, url: str, wait_for: str, not_found: str | None = None) -> FetchResult:
        """Load `url`, wait until `wait_for` (a CSS selector) is in the page, return its HTML.

        A single-page app answers 200 for any address and shows its own "page not found"
        view instead; if `not_found` (a CSS selector for that view) appears and the content
        does not, the answer is a 404 like any other missing page.

        Raises TimeoutError (the page did not load, or its content did not appear in time)
        and ConnectionError (the browser is unreachable), which are both retried. Content
        that does not appear is retried rather than given up on: a missing page shows the
        "not found" view, so a page that renders nothing is most likely slow for now.
        """
        context = self._connected_context()
        page = context.new_page()
        sent_at = datetime.now(UTC)
        try:
            try:
                response = page.goto(
                    url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS
                )
            except PlaywrightTimeoutError as error:
                raise TimeoutError(f"timed out loading {url} in the browser") from error
            status = response.status if response is not None else 200
            html = None
            if 200 <= status < 300:
                either = wait_for if not_found is None else f"{wait_for}, {not_found}"
                try:
                    # "attached": in the page at all, even if empty or hidden
                    page.wait_for_selector(
                        either, state="attached", timeout=self._render_timeout_ms
                    )
                except PlaywrightTimeoutError as error:
                    raise TimeoutError(f"{wait_for!r} did not appear on {url} in time") from error
                if page.query_selector(wait_for) is None:
                    status = NOT_FOUND  # only the "not found" view appeared
                else:
                    html = page.content()
            final_url = normalize_url(page.url)
        except PlaywrightError as error:  # anything else: the browser or its connection
            self.close()
            raise ConnectionError(f"the browser failed loading {url}: {error}") from error
        finally:
            with suppress(PlaywrightError):  # closing a page of a browser that is gone
                page.close()
        return FetchResult(
            url=url,
            final_url=final_url,
            status=status,
            html=html,
            etag=None,  # a rendered page has no validators: changes are found by hash
            last_modified=None,
            retry_after=None,
            fetched_at=sent_at,
        )

    def close(self) -> None:
        """Drop the connection and stop Playwright; the next fetch starts both again.

        Playwright must be stopped too: a thread can run only one Playwright at a time,
        so a reconnect after a lost browser would otherwise fail to start a new one.
        """
        if self._browser is not None:
            with suppress(PlaywrightError):  # it may already be disconnected
                self._browser.close()
        if self._playwright is not None:
            self._playwright.stop()
        self._playwright = None
        self._browser = None
        self._context = None

    def _connected_context(self) -> BrowserContext:
        if self._context is not None and self._browser is not None and self._browser.is_connected():
            return self._context
        self.close()
        if self._playwright is None:
            try:
                self._playwright = sync_playwright().start()
            except Exception as error:  # Playwright raises a plain Exception here
                raise ConnectionError(f"the Playwright driver could not start: {error}") from error
        try:
            self._browser = self._playwright.chromium.connect(
                self._browser_url, timeout=CONNECT_TIMEOUT_MS
            )
        except PlaywrightError as error:
            self.close()  # stop the Playwright just started, or the next try cannot start one
            raise ConnectionError(f"cannot reach the browser at {self._browser_url}") from error
        self._context = self._browser.new_context(user_agent=self._user_agent)
        self._context.route("**/*", _block_or_continue)
        return self._context
