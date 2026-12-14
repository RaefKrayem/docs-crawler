"""Qwen (Alibaba Cloud Model Studio) through its OpenAI-compatible API.

The `openai` library's own retries are off (`max_retries=0`): a failure goes straight to
the job, which retries with the Phase 1 backoff and ends in the dead-letter queue, so
every failed call is visible there instead of being retried out of sight.
"""

import logging
import math
import time
from collections.abc import Iterator, Sequence
from itertools import batched
from typing import Any, Final

import httpx2
from openai import APIError, OpenAI
from openai.types.chat import ChatCompletion
from pydantic import BaseModel, SecretStr, ValidationError

from docs_crawler.db.models import EMBED_DIM, ModelPurpose
from docs_crawler.llm.costs import cost_usd, prices_for
from docs_crawler.llm.errors import (
    ModelNotConfiguredError,
    ModelOutputRejectedError,
    from_api_error,
)
from docs_crawler.llm.interface import AnswerT, CallRecorder, ModelCallRecord, Throttle

logger = logging.getLogger(__name__)

# Model Studio accepts at most 10 texts per embedding call.
EMBED_BATCH_SIZE: Final = 10
TIMEOUT_SECONDS: Final = 60.0
# qwen3.8-flash thinks before answering unless told not to. Thinking is billed as output
# and slows every call, and these tasks (extraction, cited answers) do not need it.
NO_THINKING: Final = {"enable_thinking": False}
# The provider's default samples, so the same question could name other entities or drop a
# step of its answer from one run to the next. Extraction, answers and grading all want the
# most likely reply.
TEMPERATURE: Final = 0.0


def make_client(
    api_key: SecretStr | None, base_url: str, http_client: httpx2.Client | None = None
) -> OpenAI:
    """An API client for Qwen; raises ModelNotConfiguredError without an API key.

    Pass `settings.qwen_api_key` and `settings.qwen_base_url`. `http_client` lets tests
    answer the calls themselves (an httpx2 mock transport).
    """
    if api_key is None:
        raise ModelNotConfiguredError(
            "QWEN_API_KEY is not set: add it to .env (see .env.example) to call the models"
        )
    return OpenAI(
        api_key=api_key.get_secret_value(),
        base_url=base_url,
        max_retries=0,
        timeout=TIMEOUT_SECONDS,
        http_client=http_client,
    )


class QwenChatModel:
    """Structured answers: the reply must match a Pydantic model's JSON schema."""

    def __init__(
        self, client: OpenAI, model: str, record: CallRecorder, *, throttle: Throttle
    ) -> None:
        self.model = model
        self._prices = prices_for(model)  # fail now, not after paid calls
        self._client = client
        self._record = record
        self._throttle = throttle

    def structured(
        self, purpose: ModelPurpose, system: str, user: str, schema: type[AnswerT]
    ) -> AnswerT:
        self._throttle()
        started = time.monotonic()
        try:
            response = self._client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": schema.__name__,
                        "schema": strict_schema(schema),
                        "strict": True,
                    },
                },
                temperature=TEMPERATURE,
                extra_body=NO_THINKING,
            )
        except APIError as error:
            raise from_api_error(error) from error
        # Recorded before the answer is checked: a rejected answer was still paid for.
        self._record_usage(purpose, response, started)
        return parse_answer(response, schema)

    def _record_usage(
        self, purpose: ModelPurpose, response: ChatCompletion, started: float
    ) -> None:
        usage = response.usage
        if usage is None:
            logger.warning("model=%s purpose=%s: no token usage in the answer", self.model, purpose)
            input_tokens = output_tokens = cached = 0
        else:
            input_tokens, output_tokens = usage.prompt_tokens, usage.completion_tokens
            details = usage.prompt_tokens_details
            cached = (details.cached_tokens or 0) if details else 0
        self._record(
            ModelCallRecord(
                purpose=purpose,
                model=self.model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_tokens=cached,
                cost_usd=cost_usd(
                    self._prices,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    cached_tokens=cached,
                ),
                duration_ms=elapsed_ms(started),
            )
        )


class QwenEmbedder:
    """Length-1 vectors of `dimensions` numbers, so cosine distance is a simple product."""

    def __init__(
        self,
        client: OpenAI,
        model: str,
        record: CallRecorder,
        *,
        throttle: Throttle,
        dimensions: int = EMBED_DIM,
    ) -> None:
        self.model = model
        self.dimensions = dimensions
        self._prices = prices_for(model)
        self._client = client
        self._record = record
        self._throttle = throttle

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [
            vector
            for batch in batched(texts, EMBED_BATCH_SIZE, strict=False)
            for vector in self._embed("embed_documents", list(batch))
        ]

    def embed_query(self, text: str) -> list[float]:
        return next(self._embed("embed_query", [text]))

    def _embed(self, purpose: ModelPurpose, texts: list[str]) -> Iterator[list[float]]:
        self._throttle()
        started = time.monotonic()
        try:
            response = self._client.embeddings.create(
                model=self.model, input=texts, dimensions=self.dimensions, encoding_format="float"
            )
        except APIError as error:
            raise from_api_error(error) from error
        tokens = response.usage.prompt_tokens
        self._record(
            ModelCallRecord(
                purpose=purpose,
                model=self.model,
                input_tokens=tokens,
                output_tokens=0,
                cached_tokens=0,
                cost_usd=cost_usd(
                    self._prices, input_tokens=tokens, output_tokens=0, cached_tokens=0
                ),
                duration_ms=elapsed_ms(started),
            )
        )
        items = sorted(response.data, key=lambda item: item.index)
        if [item.index for item in items] != list(range(len(texts))):
            raise ModelOutputRejectedError(
                f"asked for {len(texts)} embeddings, got indexes {[i.index for i in items]}"
            )
        for item in items:
            yield normalized(item.embedding, self.dimensions)


def strict_schema(schema: type[BaseModel]) -> dict[str, Any]:
    """The JSON schema for strict mode, which needs every object closed to extra fields."""
    if schema.model_config.get("extra") != "forbid":
        raise ValueError(
            f"{schema.__name__} needs model_config = ConfigDict(extra='forbid') for strict "
            "structured output"
        )
    return schema.model_json_schema()


def parse_answer(response: ChatCompletion, schema: type[AnswerT]) -> AnswerT:
    """The answer as `schema`; raises ModelOutputRejectedError if it is not one."""
    choice = response.choices[0]
    if choice.finish_reason == "length":
        raise ModelOutputRejectedError("the answer was cut off at the token limit")
    if choice.message.refusal:
        raise ModelOutputRejectedError(f"the model refused: {choice.message.refusal}")
    try:
        return schema.model_validate_json(choice.message.content or "")
    except ValidationError as error:
        raise ModelOutputRejectedError(
            f"the answer does not match {schema.__name__}: {error}"
        ) from error


def normalized(vector: list[float], dimensions: int) -> list[float]:
    """The vector scaled to length 1; raises ModelOutputRejectedError if it is unusable."""
    if len(vector) != dimensions:
        raise ModelOutputRejectedError(f"expected {dimensions} numbers, got {len(vector)}")
    length = math.sqrt(math.fsum(x * x for x in vector))
    if length == 0 or not math.isfinite(length):
        raise ModelOutputRejectedError(f"the embedding has no usable length ({length})")
    return [x / length for x in vector]


def elapsed_ms(started: float) -> int:
    return round((time.monotonic() - started) * 1000)
