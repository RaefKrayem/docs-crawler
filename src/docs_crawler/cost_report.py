"""What the model calls cost: per purpose and model, and per stage.

    uv run python -m docs_crawler.cost_report > docs/cost-report.md

Run on your PC with the services up. Every paid call is stored in `model_calls` with its
tokens and its cost at the prices in llm/costs.py; one grouped query adds them up. The
stages: indexing (embedding the chunks, extracting the graph facts), asking (embedding the
question, the answer, and the graph question that names a question's entities, all
recorded as "answer"), and evaluation (the judge).
"""

import argparse
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from docs_crawler.config import get_settings
from docs_crawler.db.models import ModelCall
from docs_crawler.db.session import create_db_engine, create_session_factory

STAGES: Final[dict[str, str]] = {  # every ModelPurpose; a test checks it
    "embed_documents": "indexing",
    "extract": "indexing",
    "embed_query": "asking",
    "answer": "asking",
    "judge": "evaluation",
}
STAGE_ORDER: Final = ("indexing", "asking", "evaluation")


@dataclass(frozen=True)
class CostRow:
    """The calls of one purpose to one model, added up."""

    purpose: str
    model: str
    calls: int
    input_tokens: int
    cached_tokens: int  # part of input_tokens
    output_tokens: int
    cost_usd: Decimal
    first: datetime
    last: datetime


def cost_rows(session: Session) -> list[CostRow]:
    """One row per purpose and model, in purpose order."""
    query = (
        select(
            ModelCall.purpose,
            ModelCall.model,
            func.count(),
            func.sum(ModelCall.input_tokens),
            func.sum(ModelCall.cached_tokens),
            func.sum(ModelCall.output_tokens),
            func.sum(ModelCall.cost_usd),
            func.min(ModelCall.created_at),
            func.max(ModelCall.created_at),
        )
        .group_by(ModelCall.purpose, ModelCall.model)
        .order_by(ModelCall.purpose, ModelCall.model)
    )
    return [CostRow(*row) for row in session.execute(query).all()]


def stage_totals(rows: Sequence[CostRow]) -> dict[str, Decimal]:
    """Dollars per stage, every stage present (0 when it has no calls)."""
    totals = dict.fromkeys(STAGE_ORDER, Decimal(0))
    for row in rows:
        totals[STAGES[row.purpose]] += row.cost_usd
    return totals


def render(rows: Sequence[CostRow]) -> str:
    """The report as Markdown."""
    if not rows:
        return "# Model cost\n\nNo model calls are recorded yet.\n"
    first = min(row.first for row in rows).date()
    last = max(row.last for row in rows).date()
    lines = [
        "# Model cost",
        "",
        f"Every paid model call from {first} to {last}, from `model_calls`, at the prices "
        "in `src/docs_crawler/llm/costs.py`.",
        "",
        "| Stage | Purpose | Model | Calls | Input tokens | of which cached | "
        "Output tokens | Cost (USD) |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in sorted(rows, key=lambda row: STAGE_ORDER.index(STAGES[row.purpose])):
        lines.append(
            f"| {STAGES[row.purpose]} | {row.purpose} | {row.model} | {row.calls:,} | "
            f"{row.input_tokens:,} | {row.cached_tokens:,} | {row.output_tokens:,} | "
            f"{_dollars(row.cost_usd)} |"
        )
    totals = stage_totals(rows)
    lines += ["", "| Stage | Cost (USD) |", "| --- | ---: |"]
    lines += [f"| {stage} | {_dollars(cost)} |" for stage, cost in totals.items()]
    lines.append(f"| **total** | **{_dollars(sum(totals.values(), Decimal(0)))}** |")
    lines += [
        "",
        "Asking includes the questions the evaluation asks; evaluation is only the judge. "
        "Costs are the tokens each call reported times the list prices, so the provider's "
        "free quota and discounts are not taken off.",
    ]
    return "\n".join(lines) + "\n"


def _dollars(amount: Decimal) -> str:
    return f"{amount:.4f}"


def main(argv: Sequence[str] | None = None) -> None:
    argparse.ArgumentParser(
        prog="python -m docs_crawler.cost_report",
        description="Add up the cost of every model call, per purpose, model and stage.",
    ).parse_args(argv)
    session_factory = create_session_factory(create_db_engine(get_settings().database_url))
    with session_factory() as session:
        rows = cost_rows(session)
    print(render(rows), end="")


if __name__ == "__main__":
    main()
