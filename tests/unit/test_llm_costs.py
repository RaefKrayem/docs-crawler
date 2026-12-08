from decimal import Decimal

import pytest

from docs_crawler.llm.costs import Prices, cost_usd, prices_for

PRICES = Prices(input=Decimal("0.15"), output=Decimal("0.47"), cached_input=Decimal("0.016"))


def test_a_million_tokens_of_each_kind_costs_the_list_prices() -> None:
    cost = cost_usd(
        PRICES, input_tokens=2_000_000, output_tokens=1_000_000, cached_tokens=1_000_000
    )
    assert cost == Decimal("0.15") + Decimal("0.016") + Decimal("0.47")


@pytest.mark.parametrize(
    ("input_tokens", "cached_tokens", "output_tokens"),
    [(10, 11, 0), (10, -1, 0), (10, 0, -1)],
    ids=["more-cached-than-input", "negative-cached", "negative-output"],
)
def test_impossible_token_counts_are_refused(
    input_tokens: int, cached_tokens: int, output_tokens: int
) -> None:
    with pytest.raises(ValueError, match="impossible token counts"):
        cost_usd(
            PRICES,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
        )


def test_every_default_model_has_a_price() -> None:
    for model in ("qwen3.8-flash", "qwen-flash", "text-embedding-v4"):
        assert prices_for(model).input > 0
