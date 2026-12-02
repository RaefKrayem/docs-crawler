"""Measure how crawl speed grows with the number of workers.

    uv run python -m docs_crawler.benchmark [--workers 1 2 4] [--runs 3]
        [--latency-ms 200] [--rate 1000] [--max-pages N]
        [--out docs/benchmark/results.csv] [--chart docs/benchmark/benchmark.png]

Runs on your PC against the Docker stack (`docker compose up -d` first). For each worker
count it scales the workers, waits until that many answer, crawls the test site and reads
the crawl's start and end from the database. The test site answers each page after
`--latency-ms`, like a real site, and its rate limit is `--rate` requests per second (high,
so the rate limit is not what is measured, or low, to show that it caps the speed).

Every run is written to the CSV as soon as it ends. At the end the medians are printed,
the chart is drawn (with --chart), and the stack goes back to .env's settings and 1 worker.
"""

import argparse
import csv
import os
import re
import subprocess
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import median

import matplotlib

matplotlib.use("Agg")  # draw to a file, no window; must come before pyplot is imported
import matplotlib.pyplot as plt
from sqlalchemy.orm import Session, sessionmaker

from docs_crawler.config import get_settings
from docs_crawler.db.models import Crawl
from docs_crawler.db.session import create_db_engine, create_session_factory

CSV_FIELDS = ("workers", "run", "crawl_id", "seconds", "pages", "pages_per_minute")
WORKERS_READY_TIMEOUT_SECONDS = 180
POLL_SECONDS = 1.0


@dataclass(frozen=True)
class Run:
    workers: int
    run: int
    crawl_id: int
    seconds: float
    pages: int

    @property
    def pages_per_minute(self) -> float:
        return pages_per_minute(self.pages, self.seconds)


@dataclass(frozen=True)
class Summary:
    workers: int
    median_seconds: float
    median_pages_per_minute: float
    speedup: float  # against the fewest workers measured (normally 1)
    efficiency: float  # speedup per added worker: 1.0 is perfect scaling


def pages_per_minute(pages: int, seconds: float) -> float:
    if seconds <= 0:
        raise ValueError(f"a crawl cannot take {seconds} seconds")
    return pages * 60 / seconds


def summarize(runs: Iterable[Run]) -> list[Summary]:
    """Medians per worker count, and the speed-up against the fewest workers."""
    by_workers: dict[int, list[Run]] = {}
    for run in runs:
        by_workers.setdefault(run.workers, []).append(run)
    if not by_workers:
        return []
    base_workers = min(by_workers)
    base = median(run.pages_per_minute for run in by_workers[base_workers])
    summaries = []
    for workers in sorted(by_workers):
        group = by_workers[workers]
        speed = median(run.pages_per_minute for run in group)
        speedup = speed / base
        summaries.append(
            Summary(
                workers=workers,
                median_seconds=median(run.seconds for run in group),
                median_pages_per_minute=speed,
                speedup=speedup,
                efficiency=speedup / (workers / base_workers),
            )
        )
    return summaries


def crawl_id_from(output: str) -> int:
    """The crawl id in start_crawl's "Started full crawl 1722 of testsite ..." line."""
    found = re.search(r"\bcrawl (\d+)\b", output)
    if found is None:
        raise RuntimeError(f"start_crawl did not report a crawl id: {output.strip()!r}")
    return int(found.group(1))


def nodes_online(ping_output: str) -> int:
    """The workers that answered `celery inspect ping` ("2 nodes online."), 0 for none."""
    found = re.search(r"(\d+) nodes? online", ping_output)
    return int(found.group(1)) if found else 0


def write_csv(runs: Sequence[Run], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file, lineterminator="\n")  # the repo's line ending, not CRLF
        writer.writerow(CSV_FIELDS)
        for run in runs:
            writer.writerow(
                (run.workers, run.run, run.crawl_id, f"{run.seconds:.2f}", run.pages,
                 f"{run.pages_per_minute:.1f}")
            )  # fmt: skip


def read_csv(path: Path) -> list[Run]:
    with path.open(newline="", encoding="utf-8") as file:
        return [
            Run(
                workers=int(row["workers"]),
                run=int(row["run"]),
                crawl_id=int(row["crawl_id"]),
                seconds=float(row["seconds"]),
                pages=int(row["pages"]),
            )
            for row in csv.DictReader(file)
        ]


def draw_chart(runs: Sequence[Run], path: Path, title: str) -> None:
    """Pages per minute against workers: each run as a dot, the median as a line, and the
    speed perfect scaling would give, for comparison."""
    summaries = summarize(runs)
    if not summaries:
        raise ValueError("no runs to draw")
    workers = [summary.workers for summary in summaries]
    medians = [summary.median_pages_per_minute for summary in summaries]
    base = summaries[0]
    perfect = [base.median_pages_per_minute * count / base.workers for count in workers]

    figure, axes = plt.subplots(figsize=(7, 4.5), dpi=150)
    axes.plot(workers, perfect, "--", color="#9aa4b2", label="perfect scaling")
    axes.plot(workers, medians, "-o", color="#2b59c3", label="measured (median)")
    axes.scatter(
        [run.workers for run in runs],
        [run.pages_per_minute for run in runs],
        color="#2b59c3", alpha=0.35, s=18, label="each run",
    )  # fmt: skip
    for summary in summaries:
        axes.annotate(
            f"{summary.median_pages_per_minute:.0f}/min\nx{summary.speedup:.2f}",
            (summary.workers, summary.median_pages_per_minute),
            textcoords="offset points", xytext=(8, -26), fontsize=8,
        )  # fmt: skip
    axes.set_xticks(workers)
    axes.margins(x=0.15)  # room for the labels beside the last point
    axes.set_xlabel("workers")
    axes.set_ylabel("pages per minute")
    axes.set_ylim(bottom=0)
    axes.set_title(title, fontsize=10)
    axes.grid(alpha=0.3)
    axes.legend(fontsize=8, loc="upper left")
    figure.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path)
    plt.close(figure)


# --- the Docker side: checked by running it ---


def compose(*args: str, env: Mapping[str, str] | None = None, check: bool = True) -> str:
    done = subprocess.run(
        ["docker", "compose", *args],
        env=dict(env) if env is not None else None,
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if check and done.returncode != 0:
        raise RuntimeError(f"docker compose {' '.join(args)} failed:\n{done.stderr.strip()}")
    return done.stdout + done.stderr


def set_stack(workers: int, env: Mapping[str, str]) -> None:
    """Run `workers` workers and the test site with `env`, and wait until all answer."""
    compose("up", "-d", "--wait", "--scale", f"worker={workers}", "testsite", "worker", env=env)
    deadline = time.monotonic() + WORKERS_READY_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        ping = compose(
            "exec", "-T", "worker", "celery", "-A", "docs_crawler.worker.app",
            "inspect", "ping", "--timeout", "3", env=env, check=False,
        )  # fmt: skip
        if nodes_online(ping) == workers:
            return
        time.sleep(2)
    raise RuntimeError(
        f"{workers} workers did not all answer within {WORKERS_READY_TIMEOUT_SECONDS} s"
    )


def start_crawl(max_pages: int | None, env: Mapping[str, str]) -> int:
    cap = ["--max-pages", str(max_pages)] if max_pages else []
    out = compose(
        "exec", "-T", "worker", "python", "-m", "docs_crawler.start_crawl", "testsite", *cap,
        env=env,
    )  # fmt: skip
    return crawl_id_from(out)


def wait_until_finished(
    session_factory: sessionmaker[Session], crawl_id: int, timeout_seconds: float
) -> tuple[float, int]:
    """The crawl's duration in seconds and the pages it handled, once it has finished."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        with session_factory() as session:
            crawl = session.get_one(Crawl, crawl_id)
            if crawl.status == "failed":
                raise RuntimeError(f"crawl {crawl_id} failed")
            if crawl.status == "finished" and crawl.started_at and crawl.finished_at:
                seconds = (crawl.finished_at - crawl.started_at).total_seconds()
                return seconds, crawl.pages_fetched + crawl.pages_failed
        time.sleep(POLL_SECONDS)
    raise RuntimeError(f"crawl {crawl_id} did not finish within {timeout_seconds:.0f} s")


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m docs_crawler.benchmark", description=__doc__.split("\n\n")[0]
    )
    parser.add_argument("--workers", type=int, nargs="+", default=[1, 2, 4])
    parser.add_argument("--runs", type=int, default=3, help="crawls per worker count")
    parser.add_argument("--latency-ms", type=int, default=200, help="test site wait per page")
    parser.add_argument("--rate", type=float, default=1000, help="test site requests/second")
    parser.add_argument("--max-pages", type=int, help="stop each crawl after this many pages")
    parser.add_argument("--out", type=Path, default=Path("docs/benchmark/results.csv"))
    parser.add_argument("--chart", type=Path, help="draw the chart to this PNG")
    args = parser.parse_args(argv)

    env = {
        **os.environ,
        "TESTSITE_LATENCY_MS": str(args.latency_ms),
        "TESTSITE_REQUESTS_PER_SECOND": str(args.rate),
    }
    session_factory = create_session_factory(create_db_engine(get_settings().database_url))
    runs: list[Run] = []
    try:
        for workers in args.workers:
            set_stack(workers, env)
            for number in range(1, args.runs + 1):
                crawl_id = start_crawl(args.max_pages, env)
                seconds, pages = wait_until_finished(session_factory, crawl_id, 3600)
                runs.append(Run(workers, number, crawl_id, seconds, pages))
                write_csv(runs, args.out)
                print(f"{workers} worker(s), run {number}: crawl {crawl_id}, {pages} pages "
                      f"in {seconds:.1f} s = {runs[-1].pages_per_minute:.0f} pages/min",
                      flush=True)  # fmt: skip
    finally:
        print("Putting the stack back to .env's settings and 1 worker ...", flush=True)
        compose("up", "-d", "--wait", "--scale", "worker=1", "testsite", "worker")

    for summary in summarize(runs):
        print(f"{summary.workers} worker(s): median {summary.median_seconds:.1f} s, "
              f"{summary.median_pages_per_minute:.0f} pages/min, speed-up x{summary.speedup:.2f}, "
              f"efficiency {summary.efficiency:.0%}")  # fmt: skip
    if args.chart:
        pages = runs[0].pages if runs else 0
        draw_chart(runs, args.chart,
                   f"Test site, {pages} pages, {args.latency_ms} ms per page, "
                   f"rate limit {args.rate:g}/s")  # fmt: skip
        print(f"Chart: {args.chart}")


if __name__ == "__main__":
    main()
