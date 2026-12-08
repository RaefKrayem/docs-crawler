"""Each paid model call becomes one `model_calls` row, in its own transaction."""

from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from docs_crawler.db.models import ModelCall
from docs_crawler.llm.interface import ModelCallRecord
from docs_crawler.llm.recording import DatabaseRecorder

pytestmark = pytest.mark.integration


def test_a_recorded_call_is_stored_with_its_tokens_and_cost(session: Session) -> None:
    # Bound to the test's connection: the recorder's commit ends a savepoint, and the
    # test's final rollback still removes the row.
    factory = sessionmaker(bind=session.connection(), join_transaction_mode="create_savepoint")
    record = DatabaseRecorder(factory)

    record(
        ModelCallRecord(
            purpose="embed_documents",
            model="text-embedding-v4",
            input_tokens=987_654,
            output_tokens=0,
            cached_tokens=0,
            cost_usd=Decimal("0.06913578"),
            duration_ms=420,
        )
    )

    stored = session.execute(
        select(ModelCall).where(ModelCall.input_tokens == 987_654)
    ).scalar_one()
    assert (stored.purpose, stored.model, stored.cost_usd, stored.duration_ms) == (
        "embed_documents",
        "text-embedding-v4",
        Decimal("0.06913578"),
        420,
    )
