"""Writes each paid model call to `model_calls`, the source of the total cost report."""

from sqlalchemy.orm import Session, sessionmaker

from docs_crawler.db.models import ModelCall
from docs_crawler.llm.interface import ModelCallRecord


class DatabaseRecorder:
    """A CallRecorder that stores every call in its own short transaction.

    Its own transaction, not the job's: a call is paid for even when the job that made it
    fails and rolls back afterwards.
    """

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def __call__(self, call: ModelCallRecord) -> None:
        with self._session_factory.begin() as session:
            session.add(
                ModelCall(
                    purpose=call.purpose,
                    model=call.model,
                    input_tokens=call.input_tokens,
                    output_tokens=call.output_tokens,
                    cached_tokens=call.cached_tokens,
                    cost_usd=call.cost_usd,
                    duration_ms=call.duration_ms,
                )
            )
