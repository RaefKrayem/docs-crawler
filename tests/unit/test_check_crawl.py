from datetime import UTC, datetime, timedelta

from docs_crawler.check_crawl import busiest_second, robots_violations, smallest_gap

START = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)


def at(*seconds: float) -> list[datetime]:
    return [START + timedelta(seconds=second) for second in seconds]


def test_only_the_urls_robots_txt_refuses_are_violations() -> None:
    urls = ["https://site/docs/1", "https://site/private/x", "https://site/docs/2"]
    assert robots_violations(urls, lambda url: "/private/" not in url) == ["https://site/private/x"]


def test_requests_one_second_apart_never_share_a_second() -> None:
    assert busiest_second(at(0.5, 1.5, 2.5, 3.5)) == 1


def test_requests_in_the_same_second_are_counted_together() -> None:
    assert busiest_second(at(0.1, 0.9, 1.2)) == 2


def test_no_requests_means_a_busiest_second_of_zero() -> None:
    assert busiest_second([]) == 0


def test_the_smallest_gap_is_found_whatever_the_order() -> None:
    assert smallest_gap(at(3.0, 0.0, 1.0, 1.4)) == 0.4


def test_fewer_than_two_requests_have_no_gap() -> None:
    assert smallest_gap(at(1.0)) is None
    assert smallest_gap([]) is None
