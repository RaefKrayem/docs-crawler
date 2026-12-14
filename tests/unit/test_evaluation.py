"""The evaluation: the question set, scoring, the tables, and asking through the API."""

import json
from pathlib import Path
from typing import Any

import httpx2
import pytest

from docs_crawler.evaluate import ApiError, ask_all, dump_results, judge_sheet
from docs_crawler.rag.evaluation import (
    COUNTS,
    Category,
    Grade,
    Outcome,
    Question,
    QuestionSetError,
    Reply,
    judge_prompt,
    load_questions,
    markdown,
    recall_at_k,
    refusal_cutoff,
    score,
    summary,
)

QUESTIONS = Path(__file__).resolve().parents[2] / "eval" / "questions.json"
PY = "https://docs.python.org/3/library/json.html"
MDN = "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/JSON"


def question(category: Category = "single_fact", urls: list[str] | None = None) -> Question:
    sources = urls if urls is not None else ([] if category == "unanswerable" else [PY])
    return Question(
        id="q01",
        category=category,
        question="What does json.dumps return?",
        expected_answer="A str.",
        source_urls=sources,
    )


def reply(status: str = "done", urls: list[str] | None = None, best: float | None = 0.3) -> Reply:
    return Reply("ask-1", status, "It returns a str.", None, urls or [PY], best)


class Judge:
    """A stand-in for the judge model that says `correct` and keeps what it was asked."""

    model = "fake-judge"

    def __init__(self, correct: bool = True) -> None:
        self.correct = correct
        self.asked: list[tuple[str, str]] = []

    def structured(self, purpose: str, system: str, user: str, schema: type[Any]) -> Any:
        assert (purpose, schema) == ("judge", Grade)
        self.asked.append((system, user))
        return Grade(correct=self.correct, reason="all key facts present")


# --- the question set ---


def test_the_committed_question_set_matches_the_spec() -> None:
    questions = load_questions(QUESTIONS)
    assert len(questions) == sum(COUNTS.values()) == 30


def write(tmp_path: Path, items: list[dict[str, Any]]) -> Path:
    path = tmp_path / "questions.json"
    path.write_text(json.dumps(items), encoding="utf-8")
    return path


def test_a_question_set_with_the_wrong_counts_is_refused(tmp_path: Path) -> None:
    items = json.loads(QUESTIONS.read_text(encoding="utf-8"))[:-1]
    with pytest.raises(QuestionSetError, match="questions per category"):
        load_questions(write(tmp_path, items))


def test_repeated_ids_are_refused(tmp_path: Path) -> None:
    items = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    items[1]["id"] = items[0]["id"]
    with pytest.raises(QuestionSetError, match="ids repeat"):
        load_questions(write(tmp_path, items))


@pytest.mark.parametrize(
    ("category", "urls", "error"),
    [
        ("unanswerable", [PY], "has no source URLs"),
        ("single_fact", [], "needs at least one source URL"),
        ("multi_source", [PY, PY + "#json.loads"], "two different sites"),
        ("single_fact", ["http://docs.python.org/3/"], "https"),
    ],
)
def test_sources_must_fit_the_category(category: Category, urls: list[str], error: str) -> None:
    with pytest.raises(ValueError, match=error):
        question(category, urls)


# --- scoring ---


def test_recall_ignores_fragments_and_trailing_slashes_but_not_rank() -> None:
    assert recall_at_k([PY], ["https://x.test/1", PY + "#json.dumps"]) is True
    assert recall_at_k([MDN], ["https://x.test/1", MDN + "/"]) is True
    late = [f"https://x.test/{n}" for n in range(5)] + [PY]
    assert recall_at_k([PY], late) is False
    assert recall_at_k([], [PY]) is None


def test_an_answer_is_graded_by_the_judge() -> None:
    judge = Judge(correct=False)
    outcome = score(question(), reply(), judge, "PROMPT")
    assert (outcome.correct, outcome.judged, outcome.recall) == (False, True, True)
    assert judge.asked == [
        (
            "PROMPT",
            "Question: What does json.dumps return?\n\nExpected answer: A str.\n\n"
            "Answer to grade: It returns a str.",
        )
    ]


def test_a_refused_answerable_question_is_wrong_without_the_judge() -> None:
    judge = Judge()
    outcome = score(question(), reply("refused"), judge, "PROMPT")
    assert (outcome.correct, outcome.judged, judge.asked) == (False, False, [])


def test_an_unanswerable_question_is_right_only_when_refused() -> None:
    judge = Judge()
    refused = score(question("unanswerable"), reply("refused"), judge, "PROMPT")
    answered = score(question("unanswerable"), reply("done"), judge, "PROMPT")
    assert (refused.correct, answered.correct, refused.recall, judge.asked) == (
        True,
        False,
        None,
        [],
    )


def outcome(
    category: Category, correct: bool, recall: bool | None, status: str, best: float
) -> Outcome:
    return Outcome(question(category), reply(status, best=best), recall, correct, "r", False)


OUTCOMES = [
    outcome("single_fact", True, True, "done", 0.30),
    outcome("single_fact", False, False, "refused", 0.45),
    outcome("unanswerable", True, None, "refused", 0.62),
    outcome("unanswerable", False, None, "done", 0.55),
]


def test_the_summary_counts_recall_over_answerable_questions_only() -> None:
    rows = {row.category: row for row in summary(OUTCOMES)}
    assert (rows["single_fact"].recall, rows["single_fact"].correct) == (0.5, 0.5)
    assert (rows["unanswerable"].recall, rows["unanswerable"].refused) == (None, 1)
    assert (rows["total"].questions, rows["total"].recall, rows["total"].refused) == (4, 0.5, 2)
    assert rows["listing"].questions == 0


def test_the_markdown_has_the_summary_then_every_question() -> None:
    text = markdown("Run", OUTCOMES)
    assert "| single_fact | 2 | 50% | 50% | 1 |" in text
    assert "| unanswerable | 2 | - | 50% | 1 |" in text
    assert "| **total** | 4 | 50% | 50% | 2 |" in text
    assert text.count("| q01 |") == 4


def test_the_refusal_cutoff_lies_between_answerable_and_unanswerable() -> None:
    assert refusal_cutoff(OUTCOMES) == (0.45, 0.55)


def test_the_judge_prompt_is_a_versioned_file() -> None:
    assert "expected answer" in judge_prompt()


# --- asking through the API ---


class FakeApi:
    """The ask API: one 429 first, then each ask is pending once before it is done."""

    def __init__(self, finish: bool = True) -> None:
        self.finish = finish
        self.posts = 0
        self.reads: dict[str, int] = {}

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST":
            self.posts += 1
            if self.posts == 1:
                return httpx2.Response(429, headers={"Retry-After": "7"})
            body = json.loads(request.content)
            assert (body["mode"], body["chunker"]) == ("graph", "window")
            return httpx2.Response(202, json={"id": f"ask-{self.posts}", "status": "pending"})
        ask_id = request.url.path.rsplit("/", 1)[-1]
        self.reads[ask_id] = self.reads.get(ask_id, 0) + 1
        done = self.finish and self.reads[ask_id] > 1
        retrieved = [
            {"url": PY, "distance": 0.4},
            {"url": MDN, "distance": 0.2},
            {"url": MDN, "distance": None},
        ]
        return httpx2.Response(
            200,
            json={
                "status": "done" if done else "pending",
                "answer": {"sentences": [{"text": "One."}, {"text": "Two."}]} if done else None,
                "refusal_reason": None,
                "error": None,
                "retrieved": retrieved if done else None,
            },
        )


def client(api: FakeApi) -> httpx2.Client:
    return httpx2.Client(base_url="http://api.test/api", transport=httpx2.MockTransport(api))


def test_every_question_is_asked_and_its_answer_waited_for() -> None:
    waits: list[float] = []
    replies = ask_all(
        client(FakeApi()), [question(), question()], "graph", "window", wait=waits.append
    )

    assert waits[0] == 7.0  # the API's Retry-After, before asking again
    assert [r.ask_id for r in replies] == ["ask-2", "ask-3"]
    assert (replies[0].status, replies[0].answer, replies[0].best_distance) == (
        "done",
        "One. Two.",
        0.2,
    )
    assert replies[0].retrieved_urls == [PY, MDN, MDN]


def test_an_ask_still_pending_at_the_deadline_is_a_timeout() -> None:
    ticks = iter(range(100))
    replies = ask_all(
        client(FakeApi(finish=False)),
        [question()],
        "graph",
        "window",
        wait=lambda _: None,
        clock=lambda: float(next(ticks)),
        deadline=3,
    )
    assert replies[0].status == "timeout"


def test_an_unexpected_api_answer_stops_the_run() -> None:
    api = httpx2.MockTransport(lambda request: httpx2.Response(500, text="boom"))
    with (
        httpx2.Client(base_url="http://api.test/api", transport=api) as broken,
        pytest.raises(ApiError, match="asking q01: 500"),
    ):
        ask_all(broken, [question()], "rag", "section")


def graded(grades: list[tuple[Category, bool]]) -> list[Outcome]:
    return [
        Outcome(question(category), reply(), True, correct, "ok", judged=True)
        for category, correct in grades
    ]


def test_the_judge_sheet_takes_half_wrong_and_half_correct_grades() -> None:
    grades: list[tuple[Category, bool]] = [
        ("multi_hop", False),
        ("multi_hop", False),
        ("multi_hop", False),
        ("single_fact", False),
        ("single_fact", True),
        ("single_fact", True),
        ("listing", True),
        ("multi_hop", True),
    ]
    sheet = judge_sheet("Run", graded(grades), size=4)
    assert sheet.count("❌ wrong") == 2
    assert sheet.count("✅ correct") == 2
    # each half takes the categories in turn, not the first questions of one category
    assert sheet.count("### q01 (single_fact)") == 2
    assert sheet.count("### q01 (multi_hop)") == 2
    assert "Agreed with the judge on __ of 4 answers." in sheet


def test_the_judge_sheet_fills_a_short_half_from_the_other() -> None:
    grades: list[tuple[Category, bool]] = [
        ("single_fact", False),
        ("single_fact", True),
        ("multi_hop", True),
        ("listing", True),
    ]
    sheet = judge_sheet("Run", graded(grades), size=4)
    assert sheet.count("❌ wrong") == 1
    assert sheet.count("✅ correct") == 3


def test_the_results_file_is_json_with_one_line_per_question() -> None:
    data = {"mode": "rag", "chunker": "section", "questions": [{"id": "q01"}, {"id": "q02"}]}
    text = dump_results(data)
    assert json.loads(text) == data
    assert '  {"id": "q01"},\n  {"id": "q02"}\n ]' in text
