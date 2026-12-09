"""What the rest of the app may use: a chat model with structured answers, and an embedder.

Jobs and the API depend only on these protocols, so swapping Qwen for another provider
means one new class, not changes everywhere (the spec's "one interface" rule).
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol, TypeVar

from pydantic import BaseModel

from docs_crawler.db.models import ModelPurpose

AnswerT = TypeVar("AnswerT", bound=BaseModel)


@dataclass(frozen=True)
class ModelCallRecord:
    """One paid call, as stored in `model_calls`."""

    purpose: ModelPurpose
    model: str
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    cost_usd: Decimal
    duration_ms: int


# Where each paid call is written; the database in production, a list in tests.
CallRecorder = Callable[[ModelCallRecord], None]
# Called before every model API call; waits for, or refuses, the shared rate limit.
Throttle = Callable[[], None]


class ChatModel(Protocol):
    model: str

    def structured(
        self, purpose: ModelPurpose, system: str, user: str, schema: type[AnswerT]
    ) -> AnswerT:
        """Ask the model and return its answer as `schema`; raises ModelCallError."""
        ...


class Embedder(Protocol):
    model: str
    dimensions: int

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """One length-1 vector per text, in order; raises ModelCallError."""
        ...

    def embed_query(self, text: str) -> list[float]:
        """The length-1 vector of a search question; raises ModelCallError."""
        ...
