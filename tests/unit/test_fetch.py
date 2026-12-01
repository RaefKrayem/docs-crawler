import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx2
import pytest

from docs_crawler.crawler import fetch as fetch_module
from docs_crawler.crawler.fetch import FetchResult, PageTooLargeError, fetch, make_client
from docs_crawler.crawler.retry import Outcome, classify

UA = "DocsCrawler/1.0 (+https://github.com/RaefKrayem/docs-crawler; mailto:you@example.com)"
URL = "https://docs.python.org/3/library/json.html"
HTML = {"Content-Type": "text/html; charset=utf-8"}

Handler = Callable[[httpx2.Request], httpx2.Response]


def fetch_with(handler: Handler, url: str = URL, **headers: str) -> FetchResult:
    with make_client(UA, transport=httpx2.MockTransport(handler)) as client:
        return fetch(client, url, headers or None)


def test_a_page_gives_its_html_status_and_validators() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        headers = HTML | {"ETag": '"abc"', "Last-Modified": "Wed, 25 Nov 2026 20:00:00 GMT"}
        return httpx2.Response(200, headers=headers, text="<h1>json</h1>")

    result = fetch_with(handler)

    assert (result.status, result.html) == (200, "<h1>json</h1>")
    assert (result.url, result.final_url) == (URL, URL)
    assert (result.etag, result.last_modified) == ('"abc"', "Wed, 25 Nov 2026 20:00:00 GMT")
    assert result.fetched_at.tzinfo is not None


def test_sends_the_user_agent_and_extra_headers() -> None:
    sent: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(304)

    fetch_with(handler, **{"If-None-Match": '"abc"'})

    assert sent[0].headers["User-Agent"] == UA
    assert sent[0].headers["If-None-Match"] == '"abc"'


def test_a_redirect_gives_the_canonical_final_url() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/3/library/json.html":
            return httpx2.Response(301, headers={"Location": "/3.15/library/json.html#top"})
        return httpx2.Response(200, headers=HTML, text="<p>moved</p>")

    result = fetch_with(handler)

    assert result.final_url == "https://docs.python.org/3.15/library/json.html"
    assert result.url == URL


@pytest.mark.parametrize(
    ("status", "headers"),
    [
        pytest.param(200, {"Content-Type": "application/pdf"}, id="not-html"),
        pytest.param(404, HTML, id="error-page"),
        pytest.param(304, {}, id="not-modified"),
    ],
)
def test_only_a_successful_html_answer_keeps_its_body(status: int, headers: dict[str, str]) -> None:
    result = fetch_with(lambda request: httpx2.Response(status, headers=headers, content=b"x"))
    assert (result.status, result.html) == (status, None)


def test_retry_after_is_passed_on_raw() -> None:
    result = fetch_with(lambda request: httpx2.Response(429, headers={"Retry-After": "5"}))
    assert (result.status, result.retry_after) == (429, "5")


def test_the_charset_from_content_type_is_used() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        headers = {"Content-Type": "text/html; charset=latin-1"}
        return httpx2.Response(200, headers=headers, content="café".encode("latin-1"))

    assert fetch_with(handler).html == "café"


def test_a_body_over_the_limit_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch_module, "MAX_BODY_BYTES", 10)
    with pytest.raises(PageTooLargeError):
        fetch_with(lambda request: httpx2.Response(200, headers=HTML, content=b"x" * 11))


def raise_error(error: Exception) -> Handler:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise error

    return handler


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        pytest.param(httpx2.ReadTimeout("slow"), TimeoutError, id="read-timeout"),
        pytest.param(httpx2.ConnectTimeout("slow"), TimeoutError, id="connect-timeout"),
        pytest.param(httpx2.ConnectError("refused"), ConnectionError, id="refused"),
        pytest.param(httpx2.ReadError("reset"), ConnectionError, id="reset"),
        pytest.param(httpx2.RemoteProtocolError("closed"), ConnectionError, id="cut-off"),
    ],
)
def test_temporary_network_errors_become_builtin_errors_worth_a_retry(
    error: Exception, expected: type[Exception]
) -> None:
    with pytest.raises(expected) as raised:
        fetch_with(raise_error(error))
    assert classify(None, raised.value) is Outcome.RETRY


def test_a_permanent_error_is_not_turned_into_a_temporary_one() -> None:
    with pytest.raises(httpx2.UnsupportedProtocol) as raised:
        fetch_with(raise_error(httpx2.UnsupportedProtocol("ftp")))
    assert classify(None, raised.value) is Outcome.FAIL


def test_the_fetch_time_is_when_the_request_was_sent_not_when_it_arrived() -> None:
    before = datetime.now(UTC)

    def slow(request: httpx2.Request) -> httpx2.Response:
        time.sleep(0.3)
        return httpx2.Response(200, headers=HTML, text="<p>late</p>")

    result = fetch_with(slow)

    assert before <= result.fetched_at < before + timedelta(seconds=0.25)
