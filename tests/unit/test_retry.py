import random
from datetime import UTC, datetime

import pytest

from docs_crawler.crawler.retry import (
    Outcome,
    backoff_delay,
    classify,
    next_delay,
    parse_retry_after,
    should_dead_letter,
)

NOW = datetime(2026, 11, 25, 19, 58, 0, tzinfo=UTC)
BASE, CAP = 1.0, 60.0


# --- classify ---


@pytest.mark.parametrize(
    ("status", "outcome"),
    [
        pytest.param(200, Outcome.OK, id="200"),
        pytest.param(204, Outcome.OK, id="204"),
        pytest.param(304, Outcome.OK, id="304-not-modified"),
        pytest.param(408, Outcome.RETRY, id="408-request-timeout"),
        pytest.param(429, Outcome.RETRY, id="429-too-many-requests"),
        pytest.param(500, Outcome.RETRY, id="500"),
        pytest.param(502, Outcome.RETRY, id="502"),
        pytest.param(503, Outcome.RETRY, id="503"),
        pytest.param(504, Outcome.RETRY, id="504"),
        pytest.param(404, Outcome.REMOVED, id="404"),
        pytest.param(410, Outcome.REMOVED, id="410"),
        pytest.param(400, Outcome.FAIL, id="400"),
        pytest.param(401, Outcome.FAIL, id="401"),
        pytest.param(403, Outcome.FAIL, id="403"),
        pytest.param(501, Outcome.FAIL, id="501-not-implemented"),
        pytest.param(301, Outcome.FAIL, id="unfollowed-redirect"),
    ],
)
def test_classify_status(status: int, outcome: Outcome) -> None:
    assert classify(status, None) is outcome


@pytest.mark.parametrize(
    ("error", "outcome"),
    [
        pytest.param(TimeoutError("read timed out"), Outcome.RETRY, id="timeout"),
        pytest.param(ConnectionRefusedError(), Outcome.RETRY, id="connection-refused"),
        pytest.param(ConnectionResetError(), Outcome.RETRY, id="connection-reset"),
        pytest.param(ValueError("bad page"), Outcome.FAIL, id="other-error"),
    ],
)
def test_classify_error(error: Exception, outcome: Outcome) -> None:
    assert classify(None, error) is outcome


def test_classify_error_wins_over_status() -> None:
    assert classify(200, TimeoutError()) is Outcome.RETRY


def test_classify_needs_a_status_or_an_error() -> None:
    with pytest.raises(ValueError):
        classify(None, None)


# --- parse_retry_after ---


@pytest.mark.parametrize(
    ("value", "seconds"),
    [
        pytest.param("120", 120.0, id="seconds"),
        pytest.param(" 5 ", 5.0, id="seconds-with-spaces"),
        pytest.param("0", 0.0, id="zero"),
        pytest.param("Wed, 25 Nov 2026 20:00:00 GMT", 120.0, id="future-date"),
        pytest.param("Wed, 25 Nov 2026 19:00:00 GMT", 0.0, id="past-date"),
        pytest.param("Wed, 25 Nov 2026 20:00:00 -0000", 120.0, id="date-without-zone"),
        pytest.param(None, None, id="missing"),
        pytest.param("", None, id="empty"),
        pytest.param("soon", None, id="garbage"),
        pytest.param("-5", None, id="negative"),
        pytest.param("1.5", None, id="fraction"),
        pytest.param("\N{SUPERSCRIPT TWO}", None, id="non-ascii-digit"),
    ],
)
def test_parse_retry_after(value: str | None, seconds: float | None) -> None:
    assert parse_retry_after(value, NOW) == seconds


# --- backoff_delay ---


def test_backoff_window_doubles_until_the_cap() -> None:
    # rng.uniform(0, window) with a "random" value of 1.0 returns the window itself
    class Highest(random.Random):
        def random(self) -> float:
            return 1.0

    windows = [backoff_delay(attempt, BASE, CAP, Highest()) for attempt in range(1, 9)]
    assert windows == [1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0]


def test_backoff_stays_between_zero_and_the_cap() -> None:
    rng = random.Random(42)
    delays = [backoff_delay(attempt, BASE, CAP, rng) for attempt in range(1, 1001)]
    assert all(0 <= delay <= CAP for delay in delays)
    assert len(set(delays)) > 900  # jitter: the delays are spread out, not all the same


def test_backoff_is_repeatable_with_the_same_seed() -> None:
    assert backoff_delay(3, BASE, CAP, random.Random(7)) == backoff_delay(
        3, BASE, CAP, random.Random(7)
    )


def test_backoff_handles_very_high_attempt_numbers() -> None:
    assert 0 <= backoff_delay(10_000, BASE, CAP, random.Random(1)) <= CAP


def test_backoff_rejects_attempt_zero() -> None:
    with pytest.raises(ValueError):
        backoff_delay(0, BASE, CAP, random.Random(1))


# --- next_delay ---


def test_next_delay_uses_retry_after_when_it_is_longer() -> None:
    assert next_delay(1, 30.0, base=BASE, cap=CAP, rng=random.Random(1)) == 30.0


def test_next_delay_honours_retry_after_above_the_cap() -> None:
    assert next_delay(2, 120.0, base=BASE, cap=CAP, rng=random.Random(1)) == 120.0


def test_next_delay_without_retry_after_is_the_backoff() -> None:
    expected = backoff_delay(4, BASE, CAP, random.Random(3))
    assert next_delay(4, None, base=BASE, cap=CAP, rng=random.Random(3)) == expected


# --- should_dead_letter ---


@pytest.mark.parametrize(
    ("attempt", "dead_letter"),
    [
        pytest.param(1, False, id="first-failure"),
        pytest.param(4, False, id="one-attempt-left"),
        pytest.param(5, True, id="all-attempts-used"),
        pytest.param(6, True, id="over-the-limit"),
    ],
)
def test_should_dead_letter_after_max_attempts(attempt: int, dead_letter: bool) -> None:
    assert should_dead_letter(attempt, max_attempts=5) is dead_letter
