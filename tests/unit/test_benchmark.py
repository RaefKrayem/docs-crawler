from pathlib import Path

import pytest

from docs_crawler.benchmark import (
    Run,
    crawl_id_from,
    draw_chart,
    nodes_online,
    pages_per_minute,
    read_csv,
    summarize,
    write_csv,
)


def run(workers: int, seconds: float, number: int = 1, pages: int = 600) -> Run:
    return Run(workers=workers, run=number, crawl_id=100 + number, seconds=seconds, pages=pages)


def test_pages_per_minute() -> None:
    assert pages_per_minute(600, 120) == 300


def test_a_crawl_cannot_take_no_time() -> None:
    with pytest.raises(ValueError, match="0 seconds"):
        pages_per_minute(600, 0)


def test_summary_uses_the_median_run_so_one_slow_run_does_not_skew_it() -> None:
    (one,) = summarize([run(1, 120, 1), run(1, 120, 2), run(1, 600, 3)])
    assert (one.median_seconds, one.median_pages_per_minute) == (120, 300)


def test_speedup_and_efficiency_are_against_one_worker() -> None:
    one, two, four = summarize(
        [run(4, 40), run(1, 120), run(2, 60)]  # in any order
    )
    assert [s.workers for s in (one, two, four)] == [1, 2, 4]
    assert (one.speedup, one.efficiency) == (1, 1)
    assert (two.speedup, two.efficiency) == (2, 1)  # perfect
    assert (four.speedup, four.efficiency) == (3, 0.75)  # flattening


def test_no_runs_give_no_summary() -> None:
    assert summarize([]) == []


def test_the_crawl_id_comes_from_start_crawls_line() -> None:
    assert crawl_id_from("Started full crawl 1722 of testsite (up to 1000 pages).\n") == 1722


def test_a_missing_crawl_id_is_an_error() -> None:
    with pytest.raises(RuntimeError, match="did not report"):
        crawl_id_from("Error: robots.txt blocks the seed")


@pytest.mark.parametrize(
    ("output", "count"),
    [
        ("->  celery@a: OK\n        pong\n\n1 node online.\n", 1),
        ("->  celery@a: OK\n pong\n->  celery@b: OK\n pong\n\n2 nodes online.\n", 2),
        ("Error: No nodes replied within time constraint\n", 0),
    ],
)
def test_nodes_online(output: str, count: int) -> None:
    assert nodes_online(output) == count


def test_the_csv_keeps_every_run(tmp_path: Path) -> None:
    runs = [run(1, 120.5, 1), run(2, 61.25, 1)]
    path = tmp_path / "out" / "results.csv"

    write_csv(runs, path)

    assert read_csv(path) == runs
    assert path.read_text(encoding="utf-8").splitlines()[1] == "1,1,101,120.50,600,298.8"
    assert b"\r\n" not in path.read_bytes()  # LF, like every file in the repo


def test_the_chart_is_drawn_to_a_png(tmp_path: Path) -> None:
    path = tmp_path / "chart.png"
    draw_chart([run(1, 120), run(2, 65), run(4, 40)], path, "test")
    assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
