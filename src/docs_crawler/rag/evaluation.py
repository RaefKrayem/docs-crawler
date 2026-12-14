"""The evaluation's parts that need no network: the question set, scoring and the tables.

The spec's three measures, per question category:
- Recall@5: an expected source URL is among the first 5 chunks the ask retrieved.
- Correctness: an LLM judge compares the answer with the expected answer; a refused
  answerable question is wrong without asking the judge.
- Refusals: the share of unanswerable questions the system refused.

`docs_crawler.evaluate` runs the questions through the API and uses these.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator

from docs_crawler.llm.interface import ChatModel
from docs_crawler.prompts import load_prompt

Category = Literal["single_fact", "multi_source", "multi_hop", "listing", "unanswerable"]
# How many questions of each category the spec asks for.
COUNTS: Final[dict[Category, int]] = {
    "single_fact": 10,
    "multi_source": 6,
    "multi_hop": 8,
    "listing": 2,
    "unanswerable": 4,
}
TOP_K: Final = 5
JUDGE_PROMPT: Final = "judge.v1.md"  # in src/docs_crawler/prompts/


class QuestionSetError(ValueError):
    """The question file does not match the spec; the message says how."""


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^q\d{2}$")
    category: Category
    question: str = Field(min_length=3, max_length=500)  # what POST /api/ask accepts
    expected_answer: str = Field(min_length=1)
    source_urls: list[str]

    @model_validator(mode="after")
    def _sources_fit_the_category(self) -> "Question":
        hosts = {urlsplit(url).netloc for url in self.source_urls}
        if self.category == "unanswerable":
            if self.source_urls:
                raise ValueError("an unanswerable question has no source URLs")
        elif not self.source_urls:
            raise ValueError("an answerable question needs at least one source URL")
        if self.category == "multi_source" and len(hosts) < 2:
            raise ValueError("a multi-source question needs pages from two different sites")
        if any(urlsplit(url).scheme != "https" for url in self.source_urls):
            raise ValueError("source URLs must be https URLs")
        return self


def load_questions(path: Path) -> list[Question]:
    """The question set, checked against the spec; raises QuestionSetError."""
    try:
        questions = TypeAdapter(list[Question]).validate_json(path.read_bytes())
    except ValidationError as error:
        raise QuestionSetError(f"{path}: {error}") from error
    ids = [question.id for question in questions]
    if len(set(ids)) != len(ids):
        raise QuestionSetError(f"{path}: question ids repeat")
    counts = {category: 0 for category in COUNTS}
    for question in questions:
        counts[question.category] += 1
    if counts != COUNTS:
        raise QuestionSetError(f"{path}: {counts} questions per category, the spec asks {COUNTS}")
    return questions


def same_page(first: str, second: str) -> bool:
    """The same page: the fragment and a trailing slash do not count."""
    a, b = urlsplit(first), urlsplit(second)
    return (a.netloc, a.path.rstrip("/"), a.query) == (b.netloc, b.path.rstrip("/"), b.query)


def recall_at_k(expected: Sequence[str], retrieved: Sequence[str], k: int = TOP_K) -> bool | None:
    """Whether an expected page is among the first k retrieved; None with nothing expected."""
    if not expected:
        return None
    return any(same_page(url, hit) for url in expected for hit in retrieved[:k])


class Grade(BaseModel):
    """The judge's verdict; Qwen's strict JSON mode needs every object closed."""

    model_config = ConfigDict(extra="forbid")

    correct: bool
    reason: str


@dataclass(frozen=True)
class Reply:
    """What the API gave for one question."""

    ask_id: str | None
    status: str  # done, refused, failed, or timeout when it never finished
    answer: str  # the kept sentences, joined
    refusal: str | None
    retrieved_urls: list[str]  # in the order the ask ranked them
    best_distance: float | None  # the closest retrieved chunk to the question


@dataclass(frozen=True)
class Outcome:
    question: Question
    reply: Reply
    recall: bool | None
    correct: bool
    reason: str
    judged: bool  # graded by the LLM judge, not by a rule


def judge_prompt() -> str:
    """The judge's instructions, versioned in src/docs_crawler/prompts/."""
    return load_prompt(JUDGE_PROMPT)


def judge_message(question: Question, answer: str) -> str:
    return (
        f"Question: {question.question}\n\n"
        f"Expected answer: {question.expected_answer}\n\n"
        f"Answer to grade: {answer}"
    )


def score(question: Question, reply: Reply, chat: ChatModel, prompt: str) -> Outcome:
    """Recall and correctness of one reply; the judge is asked only about real answers."""
    recall = recall_at_k(question.source_urls, reply.retrieved_urls)
    if question.category == "unanswerable":
        refused = reply.status == "refused"
        reason = "refused" if refused else f"not refused: {reply.status}"
        return Outcome(question, reply, recall, refused, reason, judged=False)
    if reply.status != "done":
        reason = f"no answer: {reply.status} ({reply.refusal or 'no reason'})"
        return Outcome(question, reply, recall, False, reason, judged=False)
    grade = chat.structured("judge", prompt, judge_message(question, reply.answer), Grade)
    return Outcome(question, reply, recall, grade.correct, grade.reason, judged=True)


@dataclass(frozen=True)
class Row:
    """One line of the summary table."""

    category: str
    questions: int
    recall: float | None  # share of answerable questions with an expected page in the top 5
    correct: float
    refused: int


def summary(outcomes: Sequence[Outcome]) -> list[Row]:
    """A row per category, in the spec's order, and a total row."""
    groups = [[o for o in outcomes if o.question.category == c] for c in COUNTS]
    rows = [_row(category, group) for category, group in zip(COUNTS, groups, strict=True)]
    return [*rows, _row("total", list(outcomes))]


def _row(category: str, outcomes: Sequence[Outcome]) -> Row:
    recalls = [o.recall for o in outcomes if o.recall is not None]
    return Row(
        category=category,
        questions=len(outcomes),
        recall=sum(recalls) / len(recalls) if recalls else None,
        correct=sum(o.correct for o in outcomes) / len(outcomes) if outcomes else 0.0,
        refused=sum(o.reply.status == "refused" for o in outcomes),
    )


def markdown(title: str, outcomes: Sequence[Outcome]) -> str:
    """The summary table, then one line per question."""
    lines = [
        f"# {title}",
        "",
        "| Category | Questions | Recall@5 | Correct | Refused |",
        "|---|---|---|---|---|",
    ]
    for row in summary(outcomes):
        recall = "-" if row.recall is None else f"{row.recall:.0%}"
        name = f"**{row.category}**" if row.category == "total" else row.category
        lines.append(f"| {name} | {row.questions} | {recall} | {row.correct:.0%} | {row.refused} |")
    lines += [
        "",
        "Recall@5 counts answerable questions only. Refused: how many the system refused; "
        "for unanswerable questions that is the right answer.",
        "",
        "| Id | Category | Recall@5 | Correct | Best distance | Grade |",
        "|---|---|---|---|---|---|",
    ]
    for o in outcomes:
        recall = "-" if o.recall is None else ("yes" if o.recall else "no")
        distance = "-" if o.reply.best_distance is None else f"{o.reply.best_distance:.3f}"
        grader = "judge" if o.judged else "rule"
        reason = o.reason.replace("|", "/").replace("\n", " ")
        lines.append(
            f"| {o.question.id} | {o.question.category} | {recall} | "
            f"{'yes' if o.correct else 'no'} | {distance} | {grader}: {reason} |"
        )
    return "\n".join(lines) + "\n"


def refusal_cutoff(outcomes: Sequence[Outcome]) -> tuple[float | None, float | None]:
    """The farthest best distance of an answerable question, and the closest of an
    unanswerable one: a refusal cut-off between them refuses only the unanswerable."""
    answerable = [
        o.reply.best_distance
        for o in outcomes
        if o.question.category != "unanswerable" and o.reply.best_distance is not None
    ]
    unanswerable = [
        o.reply.best_distance
        for o in outcomes
        if o.question.category == "unanswerable" and o.reply.best_distance is not None
    ]
    return (max(answerable, default=None), min(unanswerable, default=None))
