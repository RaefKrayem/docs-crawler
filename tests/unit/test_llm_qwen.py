"""The Qwen client against a fake server (an httpx2 mock transport): no key, no network."""

import json
import math
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import httpx2
import pytest
from openai import OpenAI
from pydantic import BaseModel, ConfigDict, SecretStr

from docs_crawler.crawler.retry import Outcome
from docs_crawler.llm.errors import (
    ModelCallError,
    ModelNotConfiguredError,
    ModelOutputRejectedError,
    ModelRateLimitedError,
)
from docs_crawler.llm.interface import ModelCallRecord, Throttle
from docs_crawler.llm.qwen import QwenChatModel, QwenEmbedder, make_client

BASE_URL = "https://qwen.test/v1"
Handler = Callable[[httpx2.Request], httpx2.Response]


class Raise(BaseModel):
    model_config = ConfigDict(extra="forbid")
    function: str
    exception: str


class Open(BaseModel):  # no extra="forbid": strict mode cannot use it
    function: str


def client_for(handler: Handler) -> OpenAI:
    http = httpx2.Client(transport=httpx2.MockTransport(handler))
    return make_client(SecretStr("test-key"), BASE_URL, http_client=http)


def chat_reply(
    content: str | None,
    finish_reason: str = "stop",
    usage: dict[str, Any] | None = None,
) -> httpx2.Response:
    body: dict[str, Any] = {
        "id": "chat-1",
        "object": "chat.completion",
        "created": 0,
        "model": "qwen3.8-flash",
        "choices": [
            {
                "index": 0,
                "finish_reason": finish_reason,
                "message": {"role": "assistant", "content": content},
            }
        ],
    }
    if usage is not None:
        body["usage"] = usage
    return httpx2.Response(200, json=body)


USAGE = {
    "prompt_tokens": 1000,
    "completion_tokens": 200,
    "total_tokens": 1200,
    "prompt_tokens_details": {"cached_tokens": 400},
}
GOOD = '{"function": "json.loads", "exception": "json.JSONDecodeError"}'


def no_limit() -> None:
    """A throttle that always has a token."""


def chat(
    handler: Handler, throttle: Throttle = no_limit
) -> tuple[QwenChatModel, list[ModelCallRecord]]:
    calls: list[ModelCallRecord] = []
    model = QwenChatModel(client_for(handler), "qwen3.8-flash", calls.append, throttle=throttle)
    return model, calls


def embedder(
    handler: Handler, dimensions: int = 4, throttle: Throttle = no_limit
) -> tuple[QwenEmbedder, list[ModelCallRecord]]:
    calls: list[ModelCallRecord] = []
    model = QwenEmbedder(
        client_for(handler),
        "text-embedding-v4",
        calls.append,
        throttle=throttle,
        dimensions=dimensions,
    )
    return model, calls


# --- the client ---


def test_no_key_fails_at_once_naming_the_setting() -> None:
    with pytest.raises(ModelNotConfiguredError, match="QWEN_API_KEY") as error:
        make_client(None, BASE_URL)
    assert error.value.outcome is Outcome.FAIL  # no retry can add a key


def test_a_model_without_a_price_is_refused_before_any_call() -> None:
    with pytest.raises(ValueError, match="no price for model 'qwen-max'"):
        QwenChatModel(
            client_for(lambda _: chat_reply(GOOD)), "qwen-max", lambda _: None, throttle=no_limit
        )


# --- structured answers ---


def test_the_request_asks_for_strict_json_at_temperature_0_with_thinking_off() -> None:
    sent: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent.append(json.loads(request.content))
        return chat_reply(GOOD, usage=USAGE)

    model, _ = chat(handler)
    model.structured("extract", "Extract facts.", "a chunk", Raise)

    body = sent[0]
    assert body["model"] == "qwen3.8-flash"
    assert body["enable_thinking"] is False
    assert body["temperature"] == 0
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["response_format"]["json_schema"]["schema"]["additionalProperties"] is False
    assert [m["role"] for m in body["messages"]] == ["system", "user"]


def test_a_valid_answer_is_parsed_and_its_cost_recorded() -> None:
    model, calls = chat(lambda _: chat_reply(GOOD, usage=USAGE))

    answer = model.structured("extract", "s", "u", Raise)

    assert answer == Raise(function="json.loads", exception="json.JSONDecodeError")
    [call] = calls
    assert (call.purpose, call.model) == ("extract", "qwen3.8-flash")
    assert (call.input_tokens, call.output_tokens, call.cached_tokens) == (1000, 200, 400)
    # 600 x 0.15 + 400 x 0.016 + 200 x 0.47, per million tokens
    assert call.cost_usd == Decimal("0.0001904")


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        (chat_reply('{"function": "json.loads"}', usage=USAGE), "does not match Raise"),
        (chat_reply("not json", usage=USAGE), "does not match Raise"),
        (chat_reply(GOOD[:20], finish_reason="length", usage=USAGE), "cut off"),
    ],
    ids=["missing-field", "not-json", "cut-off"],
)
def test_an_unusable_answer_is_rejected_but_still_recorded(
    reply: httpx2.Response, reason: str
) -> None:
    model, calls = chat(lambda _: reply)

    with pytest.raises(ModelOutputRejectedError, match=reason) as error:
        model.structured("extract", "s", "u", Raise)

    assert error.value.outcome is Outcome.FAIL
    assert len(calls) == 1  # the tokens were paid for


def test_an_answer_without_usage_is_recorded_as_zero_tokens() -> None:
    model, calls = chat(lambda _: chat_reply(GOOD))
    model.structured("answer", "s", "u", Raise)
    assert (calls[0].input_tokens, calls[0].cost_usd) == (0, Decimal(0))


def test_a_schema_open_to_extra_fields_is_refused_before_the_call() -> None:
    model, calls = chat(lambda _: chat_reply(GOOD, usage=USAGE))
    with pytest.raises(ValueError, match="extra='forbid'"):
        model.structured("extract", "s", "u", Open)
    assert calls == []


# --- failures: classified like crawl fetches ---


def test_429_is_retried_after_the_servers_delay() -> None:
    model, calls = chat(lambda _: httpx2.Response(429, headers={"retry-after": "7"}, json={}))

    with pytest.raises(ModelCallError) as error:
        model.structured("extract", "s", "u", Raise)

    assert (error.value.outcome, error.value.status, error.value.retry_after) == (
        Outcome.RETRY,
        429,
        7.0,
    )
    assert calls == []  # nothing was answered, so nothing was paid


@pytest.mark.parametrize(
    ("status", "outcome"),
    [(503, Outcome.RETRY), (500, Outcome.RETRY), (400, Outcome.FAIL), (401, Outcome.FAIL)],
)
def test_http_errors_follow_the_phase_1_retry_rules(status: int, outcome: Outcome) -> None:
    model, _ = chat(lambda _: httpx2.Response(status, json={"error": {"message": "x"}}))
    with pytest.raises(ModelCallError) as error:
        model.structured("extract", "s", "u", Raise)
    assert error.value.outcome is outcome


@pytest.mark.parametrize(
    "network_error",
    [httpx2.ConnectTimeout("slow"), httpx2.ConnectError("refused")],
    ids=["timeout", "refused"],
)
def test_network_errors_are_retried(network_error: Exception) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise network_error

    model, _ = chat(handler)
    with pytest.raises(ModelCallError) as error:
        model.structured("extract", "s", "u", Raise)
    assert error.value.outcome is Outcome.RETRY


# --- embeddings ---


def embedding_reply(request: httpx2.Request, scale: float = 2.0) -> httpx2.Response:
    """One vector per input text, in reverse order (the API may reorder them)."""
    body = json.loads(request.content)
    texts, dims = body["input"], body["dimensions"]
    data = [
        {"object": "embedding", "index": i, "embedding": [scale * (i + 1)] * dims}
        for i in reversed(range(len(texts)))
    ]
    usage = {"prompt_tokens": 5 * len(texts), "total_tokens": 5 * len(texts)}
    return httpx2.Response(
        200, json={"object": "list", "data": data, "model": body["model"], "usage": usage}
    )


def test_documents_are_embedded_in_batches_of_ten_in_order() -> None:
    batches: list[int] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        assert (body["dimensions"], body["encoding_format"]) == (4, "float")
        batches.append(len(body["input"]))
        return embedding_reply(request)

    model, calls = embedder(handler)
    vectors = model.embed_documents([f"text {i}" for i in range(23)])

    assert batches == [10, 10, 3]
    assert len(vectors) == 23
    assert [call.purpose for call in calls] == ["embed_documents"] * 3
    assert sum(call.input_tokens for call in calls) == 5 * 23
    assert calls[0].cost_usd == Decimal("0.0000035")  # 50 tokens x $0.07 per million


def test_vectors_are_scaled_to_length_one() -> None:
    model, _ = embedder(embedding_reply)
    vector = model.embed_query("what does json.loads raise?")
    assert vector == pytest.approx([0.5, 0.5, 0.5, 0.5])
    assert math.isclose(math.fsum(x * x for x in vector), 1.0)


def test_a_query_is_recorded_as_a_query() -> None:
    model, calls = embedder(embedding_reply)
    model.embed_query("q")
    assert [call.purpose for call in calls] == ["embed_query"]


def test_a_zero_vector_is_rejected() -> None:
    model, _ = embedder(lambda request: embedding_reply(request, scale=0.0))
    with pytest.raises(ModelOutputRejectedError, match="no usable length"):
        model.embed_query("q")


def test_a_vector_of_the_wrong_size_is_rejected() -> None:
    def four_numbers(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            json={
                "object": "list",
                "data": [{"object": "embedding", "index": 0, "embedding": [1.0] * 4}],
                "model": "text-embedding-v4",
                "usage": {"prompt_tokens": 1, "total_tokens": 1},
            },
        )

    model, _ = embedder(four_numbers, dimensions=5)
    with pytest.raises(ModelOutputRejectedError, match="expected 5 numbers, got 4"):
        model.embed_query("q")


def test_a_missing_vector_is_rejected() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        reply = embedding_reply(request)
        body = reply.json()
        body["data"] = body["data"][:1]
        return httpx2.Response(200, json=body)

    model, _ = embedder(handler)
    with pytest.raises(ModelOutputRejectedError, match="asked for 2 embeddings"):
        model.embed_documents(["a", "b"])


# --- the shared rate limit ---


def test_every_call_first_waits_for_the_rate_limit() -> None:
    order: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        order.append("call")
        if request.url.path.endswith("/embeddings"):
            return embedding_reply(request)
        return chat_reply(GOOD, usage=USAGE)

    def throttle() -> None:
        order.append("token")

    chat(handler, throttle)[0].structured("answer", "s", "u", Raise)
    embedder(handler, throttle=throttle)[0].embed_documents([f"t{i}" for i in range(12)])

    assert order == ["token", "call"] * 3  # one chat call, two embedding batches


def test_a_call_the_rate_limit_holds_back_is_never_sent() -> None:
    def far_off() -> None:
        raise ModelRateLimitedError(30.0)

    def handler(request: httpx2.Request) -> httpx2.Response:
        raise AssertionError("no request may be sent")

    model, calls = chat(handler, far_off)
    with pytest.raises(ModelRateLimitedError) as error:
        model.structured("answer", "s", "u", Raise)
    assert (error.value.outcome, error.value.retry_after, calls) == (Outcome.RETRY, 30.0, [])
