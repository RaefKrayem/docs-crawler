"""Model prices, to turn each call's tokens into dollars for the cost report.

USD per 1 million tokens, Alibaba Cloud Model Studio, international (Singapore) region,
collected on 2026-12-08 from Alibaba's pages and price comparison sites. Check them in the
Model Studio console before relying on the report (task A5), and update them here.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Final

PER_TOKENS: Final = Decimal(1_000_000)


@dataclass(frozen=True)
class Prices:
    input: Decimal
    output: Decimal
    cached_input: Decimal  # input tokens served from the provider's prompt cache


PRICES: Final[dict[str, Prices]] = {
    "qwen3.8-flash": Prices(
        input=Decimal("0.15"), output=Decimal("0.47"), cached_input=Decimal("0.016")
    ),
    # The backup chat model: cheaper, thinking off by default. No cache price found, so
    # cached tokens are charged as normal input (the cost report errs high, not low).
    "qwen-flash": Prices(
        input=Decimal("0.05"), output=Decimal("0.40"), cached_input=Decimal("0.05")
    ),
    "text-embedding-v4": Prices(
        input=Decimal("0.07"), output=Decimal(0), cached_input=Decimal("0.07")
    ),
}


def prices_for(model: str) -> Prices:
    """Return the model's prices; raises ValueError for a model with no known price.

    Checked when a model client is created, so an unpriced model fails at start, not
    after a night of calls that the cost report cannot count.
    """
    try:
        return PRICES[model]
    except KeyError:
        raise ValueError(f"no price for model {model!r}; add it to PRICES in {__name__}") from None


def cost_usd(
    prices: Prices, *, input_tokens: int, output_tokens: int, cached_tokens: int
) -> Decimal:
    """Dollar cost of one call. `cached_tokens` are part of `input_tokens`."""
    if not 0 <= cached_tokens <= input_tokens or output_tokens < 0:
        raise ValueError(
            f"impossible token counts: input={input_tokens} cached={cached_tokens} "
            f"output={output_tokens}"
        )
    billed = (
        (input_tokens - cached_tokens) * prices.input
        + cached_tokens * prices.cached_input
        + output_tokens * prices.output
    )
    return billed / PER_TOKENS
