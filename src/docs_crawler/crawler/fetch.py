"""HTTP fetching: one GET per page, sent with the crawler's User-Agent.

Errors that may go away on their own come out as the builtin TimeoutError and
ConnectionError, which `retry.classify` treats as temporary. Anything else (a redirect
loop, a link to ftp://, a page too large) is raised as it is and counts as a failure.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx2

from docs_crawler.crawler.urls import normalize_url

CONNECT_TIMEOUT_SECONDS = 10.0
READ_TIMEOUT_SECONDS = 30.0
MAX_REDIRECTS = 10
# Documentation pages are well below this; a bigger answer is not a page worth keeping.
MAX_BODY_BYTES = 10 * 1024 * 1024
HTML_TYPES = ("text/html", "application/xhtml+xml")
ACCEPT = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1"


class PageTooLargeError(ValueError):
    """The body is bigger than MAX_BODY_BYTES, so it was not read to the end."""


@dataclass(frozen=True)
class FetchResult:
    """One answer from a site.

    `html` is the decoded body only for a 2xx HTML answer: error pages, files and 304s
    (which have no body) give None, so nothing useless is downloaded or stored.
    """

    url: str  # as requested
    final_url: str  # after redirects, canonical; relative links resolve against it
    status: int
    html: str | None
    etag: str | None
    last_modified: str | None
    retry_after: str | None  # raw header; `retry.parse_retry_after` reads it
    # When the request was sent: requests taken from the rate limit 1 s apart are stored
    # 1 s apart, however long each answer took to arrive.
    fetched_at: datetime


def make_client(user_agent: str, transport: httpx2.BaseTransport | None = None) -> httpx2.Client:
    """Build the client a worker reuses for every fetch (it keeps connections open).

    `transport` lets tests answer requests without a network.
    """
    return httpx2.Client(
        headers={"User-Agent": user_agent, "Accept": ACCEPT},
        follow_redirects=True,
        max_redirects=MAX_REDIRECTS,
        timeout=httpx2.Timeout(READ_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS),
        transport=transport,
    )


def fetch(client: httpx2.Client, url: str, headers: Mapping[str, str] | None = None) -> FetchResult:
    """GET `url`; `headers` adds request headers, e.g. If-None-Match for a re-crawl.

    Raises TimeoutError or ConnectionError for temporary network problems, and
    PageTooLargeError for an HTML body over MAX_BODY_BYTES.
    """
    sent_at = datetime.now(UTC)
    try:
        with client.stream("GET", url, headers=headers) as response:
            html = _read_html(response) if _is_html_success(response) else None
    except httpx2.TimeoutException as error:
        raise TimeoutError(f"timed out fetching {url}: {error!r}") from error
    except (httpx2.NetworkError, httpx2.RemoteProtocolError) as error:
        raise ConnectionError(f"connection failed fetching {url}: {error!r}") from error
    return FetchResult(
        url=url,
        final_url=normalize_url(str(response.url)),
        status=response.status_code,
        html=html,
        etag=response.headers.get("ETag"),
        last_modified=response.headers.get("Last-Modified"),
        retry_after=response.headers.get("Retry-After"),
        fetched_at=sent_at,
    )


def _is_html_success(response: httpx2.Response) -> bool:
    content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
    return response.is_success and content_type in HTML_TYPES


def _read_html(response: httpx2.Response) -> str:
    """Read the body in chunks, stopping as soon as it passes MAX_BODY_BYTES."""
    body = bytearray()
    for chunk in response.iter_bytes():
        body.extend(chunk)
        if len(body) > MAX_BODY_BYTES:
            raise PageTooLargeError(f"{response.url} is over {MAX_BODY_BYTES} bytes")
    # The charset from Content-Type, else UTF-8; a wrong byte becomes "�", never an error.
    return body.decode(response.encoding or "utf-8", errors="replace")
