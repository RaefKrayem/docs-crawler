import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pytest
from redis import Redis, ResponseError

from docs_crawler.crawler.frontier import KEY_TTL_SECONDS, Claim, Frontier

pytestmark = pytest.mark.integration

URL = "http://testsite:8000/docs/1"
NO_CAP = 1_000


def page(n: int) -> str:
    return f"http://testsite:8000/docs/{n}"


def test_the_first_claim_is_new_and_the_second_is_seen(frontier: Frontier, crawl_id: int) -> None:
    assert frontier.claim(crawl_id, URL, NO_CAP) is Claim.NEW
    assert frontier.claim(crawl_id, URL, NO_CAP) is Claim.SEEN


def test_crawls_do_not_share_their_sets(
    frontier: Frontier, crawl_id: int, redis_client: Redis
) -> None:
    frontier.claim(crawl_id, URL, NO_CAP)
    other_crawl = crawl_id + 1
    try:
        assert frontier.claim(other_crawl, URL, NO_CAP) is Claim.NEW
    finally:
        redis_client.delete(f"crawl:{other_crawl}:seen")


def test_the_page_cap_stops_new_urls_but_not_known_ones(frontier: Frontier, crawl_id: int) -> None:
    assert [frontier.claim(crawl_id, page(n), 3) for n in (1, 2, 3)] == [Claim.NEW] * 3
    assert frontier.claim(crawl_id, page(4), 3) is Claim.FULL
    assert frontier.claim(crawl_id, page(1), 3) is Claim.SEEN
    assert frontier.counts(crawl_id).seen == 3


def test_mark_done_counts_down_to_zero(frontier: Frontier, crawl_id: int) -> None:
    for n in (1, 2, 3):
        frontier.claim(crawl_id, page(n), NO_CAP)

    assert [frontier.mark_done(crawl_id, page(n)) for n in (1, 2, 3)] == [2, 1, 0]
    assert frontier.is_done(crawl_id, page(2))


def test_marking_the_same_url_done_twice_counts_once(frontier: Frontier, crawl_id: int) -> None:
    frontier.claim(crawl_id, page(1), NO_CAP)
    frontier.claim(crawl_id, page(2), NO_CAP)

    assert frontier.mark_done(crawl_id, page(1)) == 1
    assert frontier.mark_done(crawl_id, page(1)) == 1  # the job ran again
    assert frontier.counts(crawl_id).remaining == 1


def test_marking_an_unclaimed_url_done_is_an_error(frontier: Frontier, crawl_id: int) -> None:
    with pytest.raises(ResponseError, match="never claimed"):
        frontier.mark_done(crawl_id, URL)
    assert not frontier.is_done(crawl_id, URL)


def test_keys_expire_after_a_week(frontier: Frontier, crawl_id: int, redis_client: Redis) -> None:
    frontier.claim(crawl_id, URL, NO_CAP)
    frontier.mark_done(crawl_id, URL)
    for key in (f"crawl:{crawl_id}:seen", f"crawl:{crawl_id}:done"):
        assert KEY_TTL_SECONDS - 60 < int(redis_client.ttl(key)) <= KEY_TTL_SECONDS


def test_many_workers_claiming_the_same_urls_queue_each_one_once(
    frontier: Frontier, crawl_id: int
) -> None:
    urls = [page(n) for n in range(50)]

    def worker(seed: int) -> list[str]:
        order = random.Random(seed).sample(urls, len(urls))
        return [url for url in order if frontier.claim(crawl_id, url, NO_CAP) is Claim.NEW]

    with ThreadPoolExecutor(max_workers=20) as pool:
        won = [url for urls_won in pool.map(worker, range(20)) for url in urls_won]

    assert Counter(won) == Counter(urls)  # every URL won exactly once, by some worker


def test_many_workers_never_pass_the_page_cap(frontier: Frontier, crawl_id: int) -> None:
    def worker(first: int) -> int:
        new = [frontier.claim(crawl_id, page(first + n), 25) for n in range(10)]
        return new.count(Claim.NEW)

    with ThreadPoolExecutor(max_workers=20) as pool:
        total_new = sum(pool.map(worker, range(0, 200, 10)))  # 200 different URLs

    assert total_new == 25
    assert frontier.counts(crawl_id).seen == 25
