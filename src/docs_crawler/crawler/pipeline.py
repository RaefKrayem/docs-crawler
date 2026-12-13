"""Crawl one page from start to finish; a worker runs this once per queued URL.

1. Skip the job if this URL is already done in this crawl (a duplicate message).
2. Fetch the page, unless this crawl already saved an answer for it: then the job is a
   re-run after a crash, and the saved raw HTML is used instead of fetching again.
   A fetch first takes a token from the site's shared rate limit; if none is free soon,
   the job goes back to the queue with a delay instead of holding the worker.
3. In ONE transaction: the answer, the document (or the reason it was rejected), its
   links, the Phase 2 outbox event and the crawl's counters. Either all are saved or none.
   After the commit, a new version of a site in `index_sites` is sent to be indexed. If
   the worker dies before sending, the outbox event stays unprocessed and
   `python -m docs_crawler.index_pending` sends it.
4. Queue the page's links that are in scope, allowed by robots.txt, and not queued yet.
5. Mark the URL done; when nothing is left, mark the crawl finished.

Steps 4 and 5 come after the commit, so a crash leaves the job to be run again; the
re-run repeats them safely (see `_queue_children`).

A fetch that fails for a reason that may pass (429, 5xx, a timeout, a refused connection)
saves nothing and sends the job back to the queue to try again after a growing, random
wait, never shorter than the site's Retry-After. After the last attempt, or at once for a
failure that will not pass, the URL becomes a dead letter an admin can retry.
"""

import logging
import random
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol
from urllib.parse import urlsplit

import httpx2
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.orm import Session, sessionmaker

from docs_crawler.crawler import retry
from docs_crawler.crawler.fetch import FetchResult, fetch
from docs_crawler.crawler.frontier import Claim, Frontier
from docs_crawler.crawler.links import Link, extract_links
from docs_crawler.crawler.ratelimit import RateLimiter, effective_rate
from docs_crawler.crawler.robots_cache import RobotsCache
from docs_crawler.crawler.sites import SiteConfig, in_scope
from docs_crawler.db.models import CrawlMode
from docs_crawler.db.repository import (
    LatestVersion,
    add_document_event,
    count_fetch,
    create_crawl,
    document_links,
    fail_crawl,
    finish_crawl,
    get_crawl,
    get_dead_letter_for_update,
    get_fetch,
    latest_document,
    mark_page_removed,
    mark_unseen_pages_removed,
    page_validators,
    record_queued,
    reopen_crawl,
    save_dead_letter,
    save_document,
    save_fetch,
    save_links,
    save_rejection,
    update_page_after_fetch,
    upsert_page,
)
from docs_crawler.processing.change import (
    GONE_STATUSES,
    NOT_MODIFIED,
    ChangeDecision,
    conditional_headers,
    decide,
)
from docs_crawler.processing.clean import ContentNotFoundError, Site, clean_html
from docs_crawler.processing.hashing import content_hash
from docs_crawler.processing.schema import Rejection, build_document

logger = logging.getLogger(__name__)

# Everything `fetch` raises when no usable answer came back: network errors (OSError),
# pages too large or redirected to a bad URL (ValueError), and redirect loops (httpx2).
FETCH_ERRORS = (OSError, ValueError, httpx2.HTTPError)
# A worker waits this long for a rate-limit token; a longer wait sends the job back to the
# queue with a delay, so the worker can crawl another site's page meanwhile.
MAX_INLINE_WAIT_SECONDS = 1.0


class SeedBlockedError(ValueError):
    """robots.txt does not allow a crawl's seed; the crawl is not started."""


class BrowserNotConfiguredError(ValueError):
    """A site needs the browser, and BROWSER_URL is not set."""


class Renderer(Protocol):
    """Loads a page in a browser (see browser_fetch.BrowserFetcher); tests pass a fake."""

    def fetch(self, url: str, wait_for: str, not_found: str | None = None) -> FetchResult: ...


class DeadLetterRetryError(ValueError):
    """A dead letter cannot be sent back: it does not exist, or it was already sent."""


class DeadLetterNotFoundError(DeadLetterRetryError):
    """There is no dead letter with that id."""


class DeadLetterAlreadyRetriedError(DeadLetterRetryError):
    """The dead letter was sent back and its job has not ended yet."""


@dataclass(frozen=True)
class CrawlJob:
    """One queued URL. Every field is JSON-safe, because it travels through the queue."""

    crawl_id: int
    site: Site
    url: str  # canonical
    depth: int  # links away from a seed
    max_pages: int  # the crawl's page cap; children inherit it
    attempt: int = 0  # fetches of this URL already tried in this crawl and failed
    # "incremental" sends the page's ETag / Last-Modified back, so an unchanged page costs
    # a 304 instead of a download. Children inherit it.
    mode: CrawlMode = "full"


@dataclass(frozen=True)
class RetryPolicy:
    """How often, and how patiently, a failed fetch is tried again."""

    max_attempts: int = 4
    base_seconds: float = 2.0  # the first wait is up to this; each next window doubles
    cap_seconds: float = 60.0  # our own waits never grow past this
    # RabbitMQ drops a worker that holds an unacknowledged message for 30 minutes, and a
    # delayed job is held unacknowledged; a longer Retry-After is dead-lettered instead.
    max_retry_after_seconds: float = 600.0
    rng: random.Random = field(default_factory=random.Random, compare=False)


@dataclass(frozen=True)
class PipelineDeps:
    """What a worker creates once and reuses for every job; tests pass their own."""

    session_factory: sessionmaker[Session]
    frontier: Frontier
    client: httpx2.Client
    configs: Mapping[Site, SiteConfig]
    send: Callable[[CrawlJob, float], None]  # puts a job on the queue, after a delay (s)
    robots: RobotsCache
    limiter: RateLimiter
    user_agent: str  # the name robots.txt rules are matched against
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    browser: Renderer | None = None  # for render="browser" sites only
    # Queues the index job of a new version (document id, URL); None: nothing is indexed.
    send_index: Callable[[uuid.UUID, str], None] | None = None
    index_sites: frozenset[Site] = frozenset()  # sites whose new versions are indexed


# Checks a job read back from JSON (a dead letter's payload) before it is sent again.
_JOB = TypeAdapter(CrawlJob)


class Outcome(StrEnum):
    SAVED = "saved"  # a page stored for the first time: version 1
    CHANGED = "changed"  # different content: a new version, the old ones are kept
    UNCHANGED = "unchanged"  # downloaded, but the same content as the stored version
    NOT_MODIFIED = "not-modified"  # 304: the stored version is still current
    REMOVED = "removed"  # 404/410: the page is marked removed, never deleted
    REJECTED = "rejected"  # cleaned content failed validation
    NOT_HTML = "not-html"  # a 2xx answer that is not an HTML page
    HTTP_ERROR = "http-error"  # a final answer that is not content (e.g. 403)
    RETRY = "retry"  # failed for now: the job went back to the queue to try again later
    DEAD_LETTER = "dead-letter"  # gave up: stored as a dead letter an admin can retry
    RERUN = "rerun"  # this crawl had already saved the page; only steps 4-5 ran again
    RATE_LIMITED = "rate-limited"  # no token yet: the job went back to the queue to wait
    DUPLICATE = "duplicate"  # the URL was already done in this crawl; nothing ran


@dataclass(frozen=True)
class PageResult:
    outcome: Outcome
    status: int | None = None
    links: int = 0
    queued: int = 0
    remaining: int | None = None  # claimed URLs of the crawl not done yet


def start_crawl(
    deps: PipelineDeps,
    config: SiteConfig,
    max_pages: int,
    mode: CrawlMode = "full",
    *,
    requested_by: int | None = None,
    idempotency_key: str | None = None,
) -> int:
    """Create a running crawl of `config`'s site, queue its seeds, and return its id.

    The crawl row is committed first, so jobs never refer to a crawl that does not exist.
    If the seeds cannot be queued (RabbitMQ down), the crawl is marked failed instead of
    staying "running" forever, and the error is raised. Raises SeedBlockedError, before
    anything is created, if robots.txt does not allow a seed, and CrawlAlreadyStartedError,
    queuing nothing, if `requested_by` already used `idempotency_key`.
    """
    if config.render == "browser" and deps.browser is None:
        raise BrowserNotConfiguredError(f"{config.site} needs the browser: set BROWSER_URL")
    blocked = [seed for seed in config.seeds if not _robots_allow(seed, config, deps)]
    if blocked:
        raise SeedBlockedError(f"robots.txt does not allow the seed {', '.join(blocked)}")
    with deps.session_factory.begin() as session:
        crawl_id = create_crawl(
            session,
            site=config.site,
            mode=mode,
            max_pages=max_pages,
            seeds=config.seeds,
            requested_by=requested_by,
            idempotency_key=idempotency_key,
        )
    try:
        for seed in config.seeds:
            if deps.frontier.claim(crawl_id, seed, max_pages) is Claim.NEW:
                deps.send(CrawlJob(crawl_id, config.site, seed, 0, max_pages, mode=mode), 0)
        with deps.session_factory.begin() as session:
            record_queued(session, crawl_id, deps.frontier.counts(crawl_id).seen)
    except Exception:
        with deps.session_factory.begin() as session:
            fail_crawl(session, crawl_id)
        raise
    logger.info(
        "crawl=%s started: site=%s mode=%s max_pages=%s", crawl_id, config.site, mode, max_pages
    )
    return crawl_id


def retry_dead_letter(deps: PipelineDeps, dead_letter_id: int) -> CrawlJob:
    """Send a dead letter's job back to the queue for a fresh set of attempts (R38).

    The crawl gets the URL back: one failure less, running again (even if it had
    finished), and the URL no longer done, so the crawl finishes only after this job.
    If it fails again, the same dead letter is updated and counted again.
    """
    with deps.session_factory.begin() as session:
        letter = get_dead_letter_for_update(session, dead_letter_id)
        if letter is None:
            raise DeadLetterNotFoundError(f"there is no dead letter {dead_letter_id}")
        if letter.kind != "crawl" or letter.crawl_id is None:
            raise DeadLetterRetryError(f"dead letter {dead_letter_id} is a {letter.kind} job")
        if letter.retried_at is not None:
            raise DeadLetterAlreadyRetriedError(
                f"dead letter {dead_letter_id} was already sent back at {letter.retried_at}"
            )
        try:
            job = replace(_JOB.validate_python(letter.payload), attempt=0)
        except ValidationError as error:
            raise DeadLetterRetryError(f"dead letter {dead_letter_id}: bad job: {error}") from error
        letter.retried_at = datetime.now(UTC)
        reopen_crawl(session, letter.crawl_id)
    deps.frontier.reopen(job.crawl_id, job.url)
    deps.send(job, 0)
    logger.info(
        "crawl=%s url=%s sent back from dead letter %s", job.crawl_id, job.url, dead_letter_id
    )
    return job


def crawl_page(job: CrawlJob, deps: PipelineDeps) -> PageResult:
    """Run the five steps for one URL; safe to run again for the same job."""
    if deps.frontier.is_done(job.crawl_id, job.url):
        # The first run may have died between marking the URL done and finishing the
        # crawl, so this copy still finishes it if nothing is left.
        remaining = _report_progress(job, deps, deps.frontier.counts(job.crawl_id).remaining)
        return _log(job, deps, PageResult(Outcome.DUPLICATE, remaining=remaining))

    with deps.session_factory.begin() as session:
        page_id = upsert_page(session, site=job.site, url=job.url)
        saved = get_fetch(session, crawl_id=job.crawl_id, page_id=page_id)
        latest = latest_document(session, page_id)
        if saved is not None:
            # A re-run: follow the links of what was saved, the stored version for a 304.
            if saved.raw_html is None and saved.status_code == NOT_MODIFIED:
                rerun_links = _stored_links(session, latest)
            else:
                rerun_links = _links(job, deps, saved.raw_html, saved.final_url)
        validators = page_validators(session, page_id)

    if saved is not None:
        return _finish(job, deps, Outcome.RERUN, None, rerun_links, rerun=True)

    wait = _take_token(job, deps)
    if wait > 0:
        deps.send(job, wait)
        return _log(job, deps, PageResult(Outcome.RATE_LIMITED))

    # Only ask "changed since?" about a page we have a version of to compare with.
    headers = conditional_headers(*validators) if job.mode == "incremental" and latest else None
    try:
        answer = _fetch_page(job, deps, headers)
    except FETCH_ERRORS as error:
        reason = f"{type(error).__name__}: {error}"
        if retry.classify(None, error) is retry.Outcome.RETRY:
            return _retry_later(job, deps, reason, retry_after=None)
        return _dead_letter(job, deps, reason, attempts=job.attempt + 1)

    if retry.classify(answer.status, None) is retry.Outcome.RETRY:
        retry_after = retry.parse_retry_after(answer.retry_after, answer.fetched_at)
        return _retry_later(job, deps, f"HTTP {answer.status}", retry_after=retry_after)

    links = _links(job, deps, answer.html, answer.final_url)
    with deps.session_factory.begin() as session:
        if answer.status == NOT_MODIFIED:
            links = _stored_links(session, latest)  # nothing downloaded: follow the old links
        first = save_fetch(session, crawl_id=job.crawl_id, page_id=page_id, result=answer)
        if first:
            update_page_after_fetch(session, page_id, answer)
            outcome, new_version = _save_content(session, job, page_id, answer, links, latest)
            # A removed page is an answer too: the site told us the page is gone.
            ok = answer.status < 400 or answer.status in GONE_STATUSES
            count_fetch(session, job.crawl_id, ok=ok)
    if not first:  # another copy of this job saved its answer while we were fetching
        return _finish(job, deps, Outcome.RERUN, answer.status, links, rerun=True)
    if new_version is not None:
        _send_to_index(job, deps, new_version)
    return _finish(job, deps, outcome, answer.status, links, rerun=False)


def _send_to_index(job: CrawlJob, deps: PipelineDeps, document_id: uuid.UUID) -> None:
    """Queue the new version's index job, after the commit so the job finds the row."""
    if deps.send_index is not None and job.site in deps.index_sites:
        deps.send_index(document_id, job.url)


def _fetch_page(job: CrawlJob, deps: PipelineDeps, headers: dict[str, str] | None) -> FetchResult:
    """Download the page, or render it in the shared browser if its site needs that.

    A rendered page is never a conditional request: the browser loads the whole app, and
    changes are found by the content hash instead.
    """
    config = deps.configs[job.site]
    if config.render == "http":
        return fetch(deps.client, job.url, headers)
    if deps.browser is None or config.wait_for is None:
        raise BrowserNotConfiguredError(f"{job.site} needs the browser: set BROWSER_URL")
    return deps.browser.fetch(job.url, config.wait_for, config.not_found)


def _save_content(
    session: Session,
    job: CrawlJob,
    page_id: int,
    answer: FetchResult,
    links: list[Link],
    latest: LatestVersion | None,
) -> tuple[Outcome, uuid.UUID | None]:
    """Compare the answer with the stored version and store what is new; say what happened,
    and give the id of the new version, if one was saved.

    Only changed content makes a new version; old versions are kept. A page that changes
    back to an older content is not stored again: each content is kept once per page,
    and that older version already holds it.
    """
    if answer.status in GONE_STATUSES:
        mark_page_removed(session, page_id, answer.fetched_at)
        return Outcome.REMOVED, None
    if answer.status == NOT_MODIFIED and latest is not None:
        return Outcome.NOT_MODIFIED, None
    if not 200 <= answer.status < 300:
        return Outcome.HTTP_ERROR, None
    if answer.html is None:
        return Outcome.NOT_HTML, None
    try:
        page = clean_html(answer.html, job.site)
    except ContentNotFoundError as error:
        return _reject(session, job, str(error)), None
    new_hash = content_hash(page.title, page.blocks)
    decision = decide(answer.status, new_hash, latest.content_hash if latest else None)
    if decision is ChangeDecision.UNCHANGED:
        return Outcome.UNCHANGED, None
    document = build_document(
        url=job.url,
        site=job.site,
        html=answer.html,
        page=page,
        content_hash=new_hash,
        crawled_at=answer.fetched_at,
        version=1 if latest is None else latest.version + 1,
    )
    if isinstance(document, Rejection):
        return _reject(session, job, document.reason), None
    if not save_document(session, page_id, document):
        return Outcome.UNCHANGED, None  # an older version holds this content already
    save_links(session, document.id, links)
    if decision is ChangeDecision.NEW:
        add_document_event(session, document.id, "created")
        return Outcome.SAVED, document.id
    add_document_event(session, document.id, "changed")
    return Outcome.CHANGED, document.id


def _reject(session: Session, job: CrawlJob, reason: str) -> Outcome:
    save_rejection(session, crawl_id=job.crawl_id, url=job.url, reason=reason)
    logger.warning("crawl=%s url=%s rejected: %s", job.crawl_id, job.url, reason)
    return Outcome.REJECTED


def _retry_later(
    job: CrawlJob, deps: PipelineDeps, reason: str, *, retry_after: float | None
) -> PageResult:
    """Send the job back to try again after a wait, or dead-letter it when out of tries.

    Nothing is saved for the failed attempt: the crawl keeps one answer per page, and it
    must be the one that finally worked. The URL stays claimed and not done, so the crawl
    is not finished while a retry is waiting.
    """
    policy = deps.retry
    attempts = job.attempt + 1
    if retry_after is not None and retry_after > policy.max_retry_after_seconds:
        too_long = f"Retry-After {retry_after:.0f} s is over {policy.max_retry_after_seconds:.0f} s"
        return _dead_letter(job, deps, f"{reason}; {too_long}", attempts=attempts)
    if retry.should_dead_letter(attempts, policy.max_attempts):
        return _dead_letter(job, deps, reason, attempts=attempts)
    delay = retry.next_delay(
        attempts,
        retry_after,
        base=policy.base_seconds,
        cap=policy.cap_seconds,
        rng=policy.rng,
    )
    deps.send(replace(job, attempt=attempts), delay)
    logger.warning(
        "crawl=%s url=%s %s: attempt %s of %s failed, trying again in %.1f s",
        job.crawl_id,
        job.url,
        reason,
        attempts,
        policy.max_attempts,
        delay,
    )
    return _log(job, deps, PageResult(Outcome.RETRY))


def give_up(job: CrawlJob, deps: PipelineDeps, error: Exception) -> PageResult:
    """Dead-letter a job that failed in a way the pipeline does not handle (a bug).

    Without this the queue would drop the job and its crawl would wait for it forever.
    As a dead letter, the URL is finished, counted as failed, and can be retried by an
    admin once the cause is fixed.
    """
    return _dead_letter(
        job, deps, f"unexpected {type(error).__name__}: {error}", attempts=job.attempt + 1
    )


def _dead_letter(job: CrawlJob, deps: PipelineDeps, reason: str, *, attempts: int) -> PageResult:
    """Give up on the URL: store it as a dead letter, counted as failed once."""
    with deps.session_factory.begin() as session:
        stored = save_dead_letter(
            session,
            crawl_id=job.crawl_id,
            url=job.url,
            error=reason,
            attempts=attempts,
            payload=asdict(replace(job, attempt=0)),  # an admin retry starts afresh
        )
        if stored:
            count_fetch(session, job.crawl_id, ok=False)
    logger.warning(
        "crawl=%s url=%s dead-lettered after %s attempt(s): %s",
        job.crawl_id,
        job.url,
        attempts,
        reason,
    )
    return _finish(job, deps, Outcome.DEAD_LETTER, None, [], rerun=False)


def _stored_links(session: Session, latest: LatestVersion | None) -> list[Link]:
    return [] if latest is None else document_links(session, latest.id)


def _links(job: CrawlJob, deps: PipelineDeps, html: str | None, final_url: str) -> list[Link]:
    """The article's links (and its "next" link if the site paginates), or none if the
    page has no HTML or no content area.
    """
    if html is None:
        return []
    try:
        follow_next = deps.configs[job.site].follow_next
        return extract_links(html, final_url, job.site, follow_next=follow_next)
    except ContentNotFoundError:
        return []


def _finish(
    job: CrawlJob,
    deps: PipelineDeps,
    outcome: Outcome,
    status: int | None,
    links: list[Link],
    *,
    rerun: bool,
) -> PageResult:
    """Steps 4 and 5: queue new links, mark this URL done, finish the crawl if it was last."""
    queued = _queue_children(job, deps, links, rerun=rerun)
    remaining = _report_progress(job, deps, deps.frontier.mark_done(job.crawl_id, job.url))
    return _log(job, deps, PageResult(outcome, status, len(links), queued, remaining))


def _report_progress(job: CrawlJob, deps: PipelineDeps, remaining: int) -> int:
    """Copy the queued count to the crawl row, and finish the crawl when nothing is left."""
    seen = deps.frontier.counts(job.crawl_id).seen
    with deps.session_factory.begin() as session:
        if remaining == 0:
            if finish_crawl(session, job.crawl_id, seen):  # only the job that finishes it
                _mark_unseen_pages_removed(session, job, deps, seen)
        else:
            record_queued(session, job.crawl_id, seen)
    return remaining


def _mark_unseen_pages_removed(
    session: Session, job: CrawlJob, deps: PipelineDeps, seen: int
) -> None:
    """After a crawl that saw the whole site, mark the pages it did not see removed.

    That is a full crawl, started from the site's own seeds (a --seed crawl sees only a
    corner of the site), that stopped before its page cap (a capped crawl may have missed
    pages that still exist).
    """
    crawl = get_crawl(session, job.crawl_id)
    config = deps.configs[job.site]
    whole_site = (
        crawl.mode == "full" and tuple(crawl.seeds) == config.seeds and seen < crawl.max_pages
    )
    if whole_site:
        removed = mark_unseen_pages_removed(session, crawl, config.allowed_prefixes)
        logger.info("crawl=%s finished: %s pages it did not see marked removed", crawl.id, removed)


def _queue_children(job: CrawlJob, deps: PipelineDeps, links: list[Link], *, rerun: bool) -> int:
    """Send a job for each in-scope link no worker has queued yet; return how many.

    On a re-run, a link that is queued but not done may be one the crashed run claimed
    and never sent, so it is sent again. If it was sent after all, the copy finds the URL
    done (or its answer saved) and does no harm.
    """
    config = deps.configs[job.site]
    depth = job.depth + 1
    targets = dict.fromkeys(  # page order, each URL once
        link.target_url for link in links if in_scope(link.target_url, depth, config)
    )
    queued = 0
    for url in targets:
        if not _robots_allow(url, config, deps):
            # Never claimed, so the crawl's counts only include pages it may fetch.
            logger.info("crawl=%s skipped by robots.txt: %s", job.crawl_id, url)
            continue
        claim = deps.frontier.claim(job.crawl_id, url, job.max_pages)
        resend = rerun and claim is Claim.SEEN and not deps.frontier.is_done(job.crawl_id, url)
        if claim is Claim.NEW or resend:
            deps.send(replace(job, url=url, depth=depth, attempt=0), 0)
            queued += claim is Claim.NEW
    return queued


def _robots_allow(url: str, config: SiteConfig, deps: PipelineDeps) -> bool:
    return deps.robots.policy(url, config).allows(url, deps.user_agent)


def _take_token(job: CrawlJob, deps: PipelineDeps) -> float:
    """Take a token for the job's host: 0 once taken, or the wait if it is too long.

    The rate is the site's, or slower if its robots.txt asks for a Crawl-delay.
    """
    config = deps.configs[job.site]
    crawl_delay = deps.robots.policy(job.url, config).crawl_delay(deps.user_agent)
    rate = effective_rate(config.requests_per_second, crawl_delay)
    host = urlsplit(job.url).netloc
    while (wait := deps.limiter.acquire(host, rate, config.burst)) > 0:
        if wait > MAX_INLINE_WAIT_SECONDS:
            return wait
        time.sleep(wait)
    return 0.0


def _log(job: CrawlJob, deps: PipelineDeps, result: PageResult) -> PageResult:
    logger.info(
        "crawl=%s url=%s render=%s status=%s result=%s links=%s queued=%s remaining=%s",
        job.crawl_id,
        job.url,
        deps.configs[job.site].render,
        result.status,
        result.outcome,
        result.links,
        result.queued,
        result.remaining,
    )
    return result
