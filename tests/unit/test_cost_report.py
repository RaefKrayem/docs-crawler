from datetime import UTC, datetime
from decimal import Decimal

from docs_crawler.cost_report import STAGES, CostRow, render, stage_totals
from docs_crawler.db.models import MODEL_PURPOSES


def row(purpose: str, cost: str, day: int = 10, model: str = "m") -> CostRow:
    when = datetime(2026, 12, day, tzinfo=UTC)
    return CostRow(purpose, model, 2, 100, 10, 5, Decimal(cost), when, when)


def test_every_purpose_a_call_can_have_belongs_to_a_stage() -> None:
    assert set(STAGES) == set(MODEL_PURPOSES)


def test_stage_totals_add_up_the_purposes_of_each_stage() -> None:
    rows = [row("embed_documents", "0.70"), row("extract", "8.80"), row("answer", "0.31")]

    totals = stage_totals(rows)

    assert totals == {
        "indexing": Decimal("9.50"),
        "asking": Decimal("0.31"),
        "evaluation": Decimal(0),
    }


def test_the_report_lists_indexing_first_and_gives_the_total() -> None:
    rows = [row("judge", "0.03", day=14), row("answer", "0.31"), row("extract", "8.80", day=12)]

    report = render(rows)

    lines = report.splitlines()
    purposes = [line.split(" | ")[1] for line in lines if " | m | " in line]
    assert purposes == ["extract", "answer", "judge"]
    assert "| **total** | **9.1400** |" in lines
    assert "from 2026-12-10 to 2026-12-14" in report


def test_with_no_calls_the_report_says_so() -> None:
    assert "No model calls are recorded yet." in render([])
