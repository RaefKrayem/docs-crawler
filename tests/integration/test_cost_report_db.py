from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from docs_crawler.cost_report import cost_rows
from docs_crawler.db.models import ModelCall

pytestmark = pytest.mark.integration

MODEL = "cost-report-test-model"  # no real call uses it, so its rows are only this test's


def call(purpose: str, tokens: int, cost: str) -> ModelCall:
    return ModelCall(
        purpose=purpose,
        model=MODEL,
        input_tokens=tokens,
        output_tokens=tokens // 10,
        cached_tokens=tokens // 2,
        cost_usd=Decimal(cost),
        duration_ms=50,
    )


def test_calls_are_added_up_per_purpose_and_model(session: Session) -> None:
    session.add_all(
        [call("extract", 1000, "0.002"), call("extract", 500, "0.001"), call("judge", 80, "0.0005")]
    )
    session.flush()

    rows = {row.purpose: row for row in cost_rows(session) if row.model == MODEL}

    assert set(rows) == {"extract", "judge"}
    extract = rows["extract"]
    assert (extract.calls, extract.input_tokens, extract.cached_tokens, extract.output_tokens) == (
        2,
        1500,
        750,
        150,
    )
    assert extract.cost_usd == Decimal("0.003")
    assert rows["judge"].calls == 1
