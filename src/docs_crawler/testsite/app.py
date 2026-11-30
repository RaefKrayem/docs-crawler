"""A local docs-like website: paginated pages, fault endpoints and editable pages.

The crawler's failure, versioning and scaling demos run against this server, so real sites
never see those requests. Flaky counters and edited pages live in memory: run it as one
process, and expect it to forget them on restart.

Run it with `uvicorn docs_crawler.testsite.app:create_app --factory --port 8080`.
"""

import asyncio
import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import format_datetime, parsedate_to_datetime
from html import escape
from typing import Annotated

from fastapi import FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROBOTS_TXT = "User-agent: *\nDisallow: /docs/hidden/\n"
TOPICS = ("asyncio", "json", "pathlib", "logging", "typing", "sqlite3", "datetime", "re")
MAX_SLOW_SECONDS = 60
HANG_SECONDS = 300
MAX_EDIT_CHARS = 10_000
# Editable pages that page 1 links to, so a normal crawl includes pages that can change.
EDITABLE_LINKS = ("intro", "changelog")
Slug = Annotated[str, Path(pattern=r"^[a-z0-9-]{1,50}$")]


class ServerSettings(BaseSettings):
    """TESTSITE_PAGES and TESTSITE_LATENCY_MS from the environment (or `.env`)."""

    model_config = SettingsConfigDict(env_prefix="TESTSITE_", env_file=".env", extra="ignore")

    pages: int = Field(default=600, ge=1)
    # Extra wait before every /docs page: slow pages for the kill demo and the benchmark.
    latency_ms: int = Field(default=0, ge=0)


@dataclass
class EditablePage:
    text: str
    modified_at: datetime  # whole seconds, because Last-Modified has no smaller unit

    @property
    def etag(self) -> str:
        return etag_of(self.text)


@dataclass
class ServerState:
    started_at: datetime
    flaky_calls: dict[str, int] = field(default_factory=dict)
    editable: dict[str, EditablePage] = field(default_factory=dict)
    deleted: set[str] = field(default_factory=set)  # editable pages that answer 410 Gone


def create_app(settings: ServerSettings | None = None) -> FastAPI:
    """Build the app; `settings` defaults to the environment (tests pass their own)."""
    config = settings or ServerSettings()
    state = ServerState(started_at=datetime.now(UTC).replace(microsecond=0))
    # The built-in /docs (Swagger) page would clash with the docs pages; this is no API.
    app = FastAPI(title="docs-crawler testsite", docs_url=None, redoc_url=None)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/robots.txt", response_class=PlainTextResponse)
    async def robots() -> str:
        return ROBOTS_TXT

    @app.get("/")
    async def home() -> RedirectResponse:
        return RedirectResponse("/docs/1")

    @app.get("/docs/{n}")
    async def docs_page(n: Annotated[int, Path(ge=1)], request: Request) -> Response:
        if n > config.pages:
            raise HTTPException(404, f"the testsite has {config.pages} pages")
        await asyncio.sleep(config.latency_ms / 1000)
        # Like a real docs site: an ETag and Last-Modified, and a 304 when the crawler
        # sends them back and the page is the same.
        html = docs_page_html(n, config.pages)
        tag = etag_of(html)
        headers = {"ETag": tag, "Last-Modified": format_datetime(state.started_at, usegmt=True)}
        if not_modified(request, tag, state.started_at):
            return Response(status_code=304, headers=headers)
        return HTMLResponse(html, headers=headers)

    @app.get("/docs/hidden/{n}", response_class=HTMLResponse)
    async def hidden_page(n: int) -> str:
        await asyncio.sleep(config.latency_ms / 1000)
        return page_html(f"Hidden page {n}", "<p>robots.txt disallows this page.</p>")

    @app.get("/slow/{seconds}", response_class=HTMLResponse)
    async def slow(seconds: Annotated[float, Path(ge=0, le=MAX_SLOW_SECONDS)]) -> str:
        await asyncio.sleep(seconds)
        return page_html(f"Slow page ({seconds:g} s)", "<p>This page took its time.</p>")

    @app.get("/status/{code}")
    async def status(
        code: Annotated[int, Path(ge=200, le=599)],
        retry_after: Annotated[int | None, Query(ge=0)] = None,
    ) -> Response:
        headers = {"Retry-After": str(retry_after)} if retry_after is not None else None
        body = "" if code in (204, 304) else f"status {code}"  # these two never have a body
        return PlainTextResponse(body, status_code=code, headers=headers)

    @app.get("/flaky/{key}", response_class=HTMLResponse)
    async def flaky(
        key: Slug,
        fail: Annotated[int, Query(ge=0)] = 2,
        status: Annotated[int, Query(ge=400, le=599)] = 503,
        retry_after: Annotated[int | None, Query(ge=0)] = None,
    ) -> Response:
        """The first `fail` calls for `key` answer `status` (with Retry-After if given)."""
        calls = state.flaky_calls.get(key, 0) + 1
        state.flaky_calls[key] = calls
        if calls <= fail:
            headers = {"Retry-After": str(retry_after)} if retry_after is not None else None
            return PlainTextResponse(
                f"failure {calls} of {fail}", status_code=status, headers=headers
            )
        return HTMLResponse(page_html(f"Flaky page {key}", f"<p>Worked on call {calls}.</p>"))

    @app.get("/hang", response_class=HTMLResponse)
    async def hang() -> str:
        await asyncio.sleep(HANG_SECONDS)
        return page_html("Hung page", "<p>Nobody should wait this long.</p>")

    @app.get("/editable/{slug}")
    async def read_editable(slug: Slug, request: Request) -> Response:
        if slug in state.deleted:
            return PlainTextResponse(f"{slug} was deleted", status_code=410)
        page = state.editable.get(slug) or EditablePage(
            text=f"Original text of {slug}.", modified_at=state.started_at
        )
        headers = {
            "ETag": page.etag,
            "Last-Modified": format_datetime(page.modified_at, usegmt=True),
        }
        if not_modified(request, page.etag, page.modified_at):
            return Response(status_code=304, headers=headers)
        paragraphs = "".join(f"<p>{escape(part)}</p>" for part in page.text.split("\n\n"))
        return HTMLResponse(page_html(f"Editable page {slug}", paragraphs), headers=headers)

    @app.put("/editable/{slug}", status_code=204)
    async def edit(slug: Slug, request: Request) -> None:
        text = (await request.body()).decode("utf-8", errors="replace").strip()
        if not text or len(text) > MAX_EDIT_CHARS:
            raise HTTPException(422, f"send 1 to {MAX_EDIT_CHARS} characters of plain text")
        now = datetime.now(UTC).replace(microsecond=0)
        state.editable[slug] = EditablePage(text=text, modified_at=now)
        state.deleted.discard(slug)  # putting a deleted page back brings it back

    @app.delete("/editable/{slug}", status_code=204)
    async def delete_editable(slug: Slug) -> None:
        """Make the page answer 410 Gone, until it is PUT again."""
        state.deleted.add(slug)

    return app


def etag_of(text: str) -> str:
    return '"' + hashlib.sha256(text.encode()).hexdigest()[:16] + '"'


def not_modified(request: Request, etag: str, modified_at: datetime) -> bool:
    """Answer a conditional GET; If-None-Match wins over If-Modified-Since, as in RFC 9110."""
    if_none_match = request.headers.get("If-None-Match")
    if if_none_match is not None:
        return etag in (tag.strip() for tag in if_none_match.split(","))
    if_modified_since = request.headers.get("If-Modified-Since")
    if if_modified_since is None:
        return False
    try:
        since = parsedate_to_datetime(if_modified_since)
    except (TypeError, ValueError):
        return False  # an unreadable date is ignored, so the full page is sent
    if since.tzinfo is None:  # HTTP dates are always GMT
        since = since.replace(tzinfo=UTC)
    return modified_at <= since


def docs_page_html(n: int, pages: int) -> str:
    """Page n of the paginated docs: text, a table on every 10th page, and links."""
    topic = TOPICS[n % len(TOPICS)]
    see_also = (n * 7) % pages + 1  # links across the site, so it is a web and not a chain
    body = [
        f"<p>This page explains {topic}, part {n} of the testsite guide.</p>",
        "<h2>Details</h2>",
        f"<p>Use {topic} with care: every example on page {n} is made up for testing.</p>",
    ]
    if n % 10 == 0:
        body.append(
            "<table><caption>Options</caption>"
            "<tr><th>Name</th><th>Type</th><th>Default</th></tr>"
            f"<tr><td>{topic}_timeout</td><td>float</td><td>{n / 10:g}</td></tr>"
            f"<tr><td>{topic}_retries</td><td>int</td><td>{n % 7}</td></tr>"
            "</table>"
        )
    if n == 1:
        body.append('<p>Do not crawl <a href="/docs/hidden/1">the hidden page</a>.</p>')
        body.append(
            "<p>Pages that change: "
            + ", ".join(f'<a href="/editable/{slug}">{slug}</a>' for slug in EDITABLE_LINKS)
            + ".</p>"
        )
    body.append(f'<p>See also <a href="/docs/{see_also}">page {see_also}</a>.</p>')
    pager = []
    if n > 1:
        pager.append(f'<a rel="prev" href="/docs/{n - 1}">Previous</a>')
    if n < pages:
        pager.append(f'<a rel="next" href="/docs/{n + 1}">Next</a>')
    body.append(f'<p class="pager">{" ".join(pager)}</p>')
    return page_html(f"{topic} guide, part {n}", "".join(body))


def page_html(title: str, body: str) -> str:
    """Wrap `body` in a page whose article is <main id="content">, like the real sites.

    The nav and footer outside it are menus the cleaner must drop. `title` is escaped;
    `body` must already be safe HTML.
    """
    safe_title = escape(title)
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f"<title>{safe_title} | Testsite docs</title></head><body>"
        '<nav><a href="/docs/1">Testsite docs</a></nav>'
        f'<main id="content"><h1>{safe_title}</h1>{body}</main>'
        "<footer>Local test server for docs-crawler</footer>"
        "</body></html>"
    )
