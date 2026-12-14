"""Run the evaluation questions through the API, grade the answers and write the results.

    uv run python -m docs_crawler.evaluate --mode rag --chunker section

Run it on the host from the repository root, with the stack up: it logs in to the
running API as the viewer (VIEWER_USERNAME and VIEWER_PASSWORD from .env), asks every
question in eval/questions.json, waits for the answers, has the judge model grade them
(src/docs_crawler/prompts/judge.v1.md), and writes <out>/<mode>-<chunker>.json and .md
(--out, default eval/results). The API allows a viewer 10 questions a minute, so a run
takes a few minutes.

`--judge-sheet` also writes a check sheet of 10 judge grades for a person to tick.
"""

import argparse
import json
import logging
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, get_args

import httpx2
from redis import Redis

from docs_crawler.api.settings import get_api_settings
from docs_crawler.config import get_settings
from docs_crawler.crawler.ratelimit import RateLimiter
from docs_crawler.db.models import AskMode, Chunker
from docs_crawler.db.session import create_db_engine, create_session_factory
from docs_crawler.llm.interface import ChatModel
from docs_crawler.llm.qwen import QwenChatModel, make_client
from docs_crawler.llm.ratelimit import ModelRateLimit
from docs_crawler.llm.recording import DatabaseRecorder
from docs_crawler.rag.evaluation import (
    COUNTS,
    JUDGE_PROMPT,
    TOP_K,
    Outcome,
    Question,
    Reply,
    judge_prompt,
    load_questions,
    markdown,
    refusal_cutoff,
    score,
)

POLL_SECONDS: Final = 3.0
DEADLINE_SECONDS: Final = 1200.0  # for the whole run's answers
SHEET_SIZE: Final = 10
logger = logging.getLogger(__name__)


class ApiError(RuntimeError):
    """The API answered something the evaluation cannot use; the message says what."""


def login(client: httpx2.Client, username: str, password: str) -> None:
    response = client.post("/auth/login", json={"username": username, "password": password})
    if response.status_code != 200:
        raise ApiError(f"login as {username!r} failed: {response.status_code}")


def submit(
    client: httpx2.Client,
    question: Question,
    mode: AskMode,
    chunker: Chunker,
    wait: Callable[[float], None],
) -> str:
    """Queue one ask and return its id, waiting out the API's per-user limit (429)."""
    body = {"question": question.question, "mode": mode, "chunker": chunker}
    while True:
        response = client.post("/ask", json=body)
        if response.status_code == 202:
            ask_id: str = response.json()["id"]
            return ask_id
        if response.status_code != 429:
            raise ApiError(f"asking {question.id}: {response.status_code} {response.text[:200]}")
        wait(float(response.headers.get("Retry-After", "6")))


def collect(
    client: httpx2.Client,
    ask_ids: Sequence[str],
    wait: Callable[[float], None],
    clock: Callable[[], float],
    deadline: float,
) -> dict[str, dict[str, Any]]:
    """The asks once they are no longer pending, or as they are at the deadline."""
    asks: dict[str, dict[str, Any]] = {}
    pending = list(ask_ids)
    end = clock() + deadline
    while pending:
        for ask_id in list(pending):
            response = client.get(f"/ask/{ask_id}")
            if response.status_code != 200:
                raise ApiError(f"reading ask {ask_id}: {response.status_code}")
            asks[ask_id] = response.json()
            if asks[ask_id]["status"] != "pending":
                pending.remove(ask_id)
        if pending and clock() >= end:
            logger.warning("%s asks still pending at the deadline", len(pending))
            break
        if pending:
            wait(POLL_SECONDS)
    return asks


def reply_of(ask_id: str, ask: dict[str, Any]) -> Reply:
    status = ask["status"] if ask["status"] != "pending" else "timeout"
    retrieved = ask.get("retrieved") or []
    distances = [hit["distance"] for hit in retrieved if hit.get("distance") is not None]
    sentences = (ask.get("answer") or {}).get("sentences", [])
    return Reply(
        ask_id=ask_id,
        status=status,
        answer=" ".join(sentence["text"] for sentence in sentences),
        refusal=ask.get("refusal_reason") or ask.get("error"),
        retrieved_urls=[hit["url"] for hit in retrieved],
        best_distance=min(distances, default=None),
    )


def ask_all(
    client: httpx2.Client,
    questions: Sequence[Question],
    mode: AskMode,
    chunker: Chunker,
    *,
    wait: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    deadline: float = DEADLINE_SECONDS,
) -> list[Reply]:
    """Ask every question, then wait for every answer; the replies in question order."""
    ask_ids = []
    for question in questions:
        ask_ids.append(submit(client, question, mode, chunker, wait))
        logger.info("asked %s", question.id)
    asks = collect(client, ask_ids, wait, clock, deadline)
    return [reply_of(ask_id, asks[ask_id]) for ask_id in ask_ids]


def judge_sheet(title: str, outcomes: Sequence[Outcome], size: int = SHEET_SIZE) -> str:
    """A check sheet of judge grades: half graded wrong and half graded correct, so the
    check finds a judge that is too strict as well as one that lets wrong answers through.
    Each half takes the categories in turn; when one half runs short, the other fills in."""
    wrong = _categories_in_turn([o for o in outcomes if o.judged and not o.correct])
    right = _categories_in_turn([o for o in outcomes if o.judged and o.correct])
    wrong_count = min(len(wrong), max(size // 2, size - len(right)))
    chosen = wrong[:wrong_count] + right[: size - wrong_count]
    lines = [
        f"# Judge check: {title}",
        "",
        "> [!IMPORTANT]",
        "> **What to do:** for each answer, read the expected answer and the answer the system",
        "> gave, decide yourself whether it is correct, then tick **Agree** if the judge decided",
        "> the same, or **Disagree** and say why. Then fill in the [Result](#result).",
        "",
    ]
    for o in chosen:
        verdict = "✅ correct" if o.correct else "❌ wrong"
        lines += [
            "---",
            "",
            f"### {o.question.id} ({o.question.category}). {o.question.question}",
            "",
            f"**Expected answer:** {o.question.expected_answer}",
            "",
            f"**System's answer:** {o.reply.answer}",
            "",
            f"**Judge:** {verdict}: {o.reason}",
            "",
            "- [ ] 👍 **Agree**",
            "- [ ] 👎 **Disagree**, because: ",
            "",
        ]
    lines += [
        "---",
        "",
        "## Result",
        "",
        f"Agreed with the judge on __ of {len(chosen)} answers.",
        "",
        "Checked by: ______ on ______",
        "",
    ]
    return "\n".join(lines)


def _categories_in_turn(outcomes: Sequence[Outcome]) -> list[Outcome]:
    """One question from each category in turn, keeping the question order inside each."""
    groups = [[o for o in outcomes if o.question.category == c] for c in COUNTS]
    return [
        group[i]
        for i in range(max(map(len, groups), default=0))
        for group in groups
        if i < len(group)
    ]


def results_json(
    mode: str, chunker: str, started: datetime, outcomes: Sequence[Outcome]
) -> dict[str, Any]:
    return {
        "mode": mode,
        "chunker": chunker,
        "started_at": started.isoformat(timespec="seconds"),
        "judge_prompt": f"src/docs_crawler/prompts/{JUDGE_PROMPT}",
        "questions": [
            {
                "id": o.question.id,
                "category": o.question.category,
                "ask_id": o.reply.ask_id,
                "status": o.reply.status,
                f"recall_at_{TOP_K}": o.recall,
                "correct": o.correct,
                "graded_by": "judge" if o.judged else "rule",
                "reason": o.reason,
                "best_distance": o.reply.best_distance,
                "top_urls": o.reply.retrieved_urls[:TOP_K],
                "answer": o.reply.answer,
                "refusal": o.reply.refusal,
            }
            for o in outcomes
        ],
    }


def dump_results(data: dict[str, Any]) -> str:
    """The results as JSON with one line per question, so a new run's diff shows which
    questions changed."""
    head = {key: value for key, value in data.items() if key != "questions"}
    lines = [json.dumps(item, ensure_ascii=False) for item in data["questions"]]
    body = json.dumps(head, indent=1, ensure_ascii=False)[:-2]  # without the closing "\n}"
    return body + ',\n "questions": [\n  ' + ",\n  ".join(lines) + "\n ]\n}\n"


def judge_model() -> ChatModel:
    """The answer model, recorded in model_calls and sharing the workers' rate limit."""
    settings = get_settings()
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    return QwenChatModel(
        make_client(settings.qwen_api_key, settings.qwen_base_url),
        settings.llm_answer_model,
        DatabaseRecorder(create_session_factory(create_db_engine(settings.database_url))),
        throttle=ModelRateLimit(RateLimiter(redis), settings.model_requests_per_minute),
    )


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--mode", choices=get_args(AskMode), default="rag")
    parser.add_argument("--chunker", choices=get_args(Chunker), default="section")
    parser.add_argument("--api-url", default="http://localhost:8000/api")
    parser.add_argument("--questions", type=Path, default=Path("eval/questions.json"))
    parser.add_argument("--out", type=Path, default=Path("eval/results"))
    parser.add_argument("--judge-sheet", action="store_true", help="also write a check sheet")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx2").setLevel(logging.WARNING)

    questions = load_questions(args.questions)
    api = get_api_settings()
    chat = judge_model()  # fails now, before any question is asked, if Qwen is not set up
    prompt = judge_prompt()
    started = datetime.now(UTC)
    with httpx2.Client(base_url=args.api_url, timeout=60) as client:
        login(client, api.viewer_username, api.viewer_password.get_secret_value())
        replies = ask_all(client, questions, args.mode, args.chunker)
    outcomes = [score(q, r, chat, prompt) for q, r in zip(questions, replies, strict=True)]

    name = f"{args.mode}-{args.chunker}"
    title = f"Evaluation: mode {args.mode}, chunker {args.chunker}"
    args.out.mkdir(parents=True, exist_ok=True)
    report = markdown(title, outcomes)
    (args.out / f"{name}.md").write_text(report, encoding="utf-8")
    data = results_json(args.mode, args.chunker, started, outcomes)
    (args.out / f"{name}.json").write_text(dump_results(data), encoding="utf-8")
    if args.judge_sheet:
        (args.out / f"{name}-judge-check.md").write_text(
            judge_sheet(title, outcomes), encoding="utf-8"
        )
    farthest, closest = refusal_cutoff(outcomes)
    print(report)
    print(
        f"Best distance: farthest answerable {farthest}, closest unanswerable {closest}; "
        "a refusal cut-off between them refuses only the unanswerable questions."
    )
    print(f"Wrote {args.out / name}.md and .json ({len(replies)} asks).")


if __name__ == "__main__":
    main()
