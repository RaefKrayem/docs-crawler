"""Retry policy: which failed fetches are worth trying again, and when.

`attempt` always means the number of attempts already made for a job: 1 after the first
failed try, 2 after the second, and so on.
"""

import random
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from enum import StrEnum

# Temporary problems: the same request may well work a little later.
RETRY_STATUSES = frozenset(
    {
        408,  # Request Timeout
        429,  # Too Many Requests: we are going too fast
        500,  # Internal Server Error
        502,  # Bad Gateway
        503,  # Service Unavailable
        504,  # Gateway Timeout
    }
)
GONE_STATUSES = frozenset({404, 410})
NOT_MODIFIED = 304


class Outcome(StrEnum):
    OK = "ok"  # 2xx or 304: use the answer
    RETRY = "retry"  # temporary problem: try again later
    REMOVED = "removed"  # 404/410: the page is gone, mark it removed
    FAIL = "fail"  # will not get better by retrying: send to the dead-letter queue


def classify(status: int | None, error: Exception | None) -> Outcome:
    """Classify one fetch attempt by its HTTP status, or by the error if there was no answer.

    Network errors count as temporary: TimeoutError and ConnectionError (refused, reset,
    aborted). The fetcher maps its HTTP library's exceptions to these builtin types, so
    this module does not depend on that library. Any other error is a FAIL.
    """
    if error is not None:
        return Outcome.RETRY if isinstance(error, TimeoutError | ConnectionError) else Outcome.FAIL
    if status is None:
        raise ValueError("classify needs an HTTP status or an error")
    if 200 <= status < 300 or status == NOT_MODIFIED:
        return Outcome.OK
    if status in RETRY_STATUSES:
        return Outcome.RETRY
    if status in GONE_STATUSES:
        return Outcome.REMOVED
    return Outcome.FAIL


def parse_retry_after(value: str | None, now: datetime) -> float | None:
    """Return how many seconds a Retry-After header asks us to wait, or None if unusable.

    The header is either whole seconds ("120") or an HTTP date
    ("Wed, 25 Nov 2026 20:00:00 GMT"); `now` (timezone-aware) turns a date into seconds.
    A date in the past means "no need to wait" (0). Missing or malformed values give None.
    """
    if value is None or not value.strip():
        return None
    text = value.strip()
    if text.isascii() and text.isdigit():  # isdigit() alone also accepts "²", which float() rejects
        return float(text)
    try:
        moment = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:  # HTTP dates are always GMT
        moment = moment.replace(tzinfo=UTC)
    return max(0.0, (moment - now).total_seconds())


def backoff_delay(attempt: int, base: float, cap: float, rng: random.Random) -> float:
    """Return a random wait in seconds before the next try ("full jitter").

    The window doubles with each attempt (base, 2*base, 4*base, ...) up to `cap`, and the
    wait is picked at random inside it, so many workers that failed together do not all
    retry at the same moment. `rng` is passed in so tests can use a fixed seed.
    """
    if attempt < 1:
        raise ValueError(f"attempt counts tries already made, so it starts at 1, not {attempt}")
    # Past ~60 doublings the window is far beyond any cap; stopping there avoids overflow.
    window = min(cap, base * 2 ** min(attempt - 1, 60))
    return rng.uniform(0, window)


def next_delay(
    attempt: int,
    retry_after: float | None,
    *,
    base: float,
    cap: float,
    rng: random.Random,
) -> float:
    """Return the wait before the next try: the backoff, but never less than Retry-After.

    The cap limits only our own backoff. A Retry-After from the server is honoured even when
    it is longer, because ignoring it is exactly what the site asked us not to do.
    """
    return max(retry_after or 0.0, backoff_delay(attempt, base, cap, rng))


def should_dead_letter(attempt: int, max_attempts: int) -> bool:
    """Return True when the job has used all its attempts and must go to the dead-letter queue."""
    return attempt >= max_attempts
