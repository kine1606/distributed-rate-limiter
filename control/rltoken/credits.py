"""Credit arithmetic shared by admission and confirmed-usage settlement."""

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


MODEL_ID = "gpt-6-luna"
TARIFF_ID = "luna-standard-v1"
UNCACHED_INPUT_TENTHS = 10
CACHED_INPUT_TENTHS = 1
OUTPUT_TENTHS = 50
MAX_INPUT_TOKENS = 8_192
MIN_OUTPUT_TOKENS = 16
MAX_OUTPUT_TOKENS = 1_024
MAX_CREDIT_TENTHS = (1 << 63) - 1

CreditTenths = Annotated[int, Field(ge=0, le=MAX_CREDIT_TENTHS)]
InputCount = Annotated[int, Field(ge=1, le=MAX_INPUT_TOKENS)]


class RequestBudget(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    input_tokens: InputCount
    max_output_tokens: Annotated[int, Field(ge=MIN_OUTPUT_TOKENS, le=MAX_OUTPUT_TOKENS)]

    @property
    def hold_tenths(self) -> int:
        return self.input_tokens * UNCACHED_INPUT_TENTHS + self.max_output_tokens * OUTPUT_TENTHS


class Usage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    input_tokens: Annotated[int, Field(ge=0, le=MAX_INPUT_TOKENS)]
    cached_input_tokens: Annotated[int, Field(ge=0, le=MAX_INPUT_TOKENS)]
    output_tokens: Annotated[int, Field(ge=0, le=MAX_OUTPUT_TOKENS)]


@dataclass(frozen=True)
class Admission:
    error: Literal["insufficient_balance", "daily_credit_limit"] | None
    max_output_tokens_allowed: int | None


def admission(budget: RequestBudget, wallet_tenths: int, daily_tenths: int) -> Admission:
    """Evaluate a snapshot. A ledger must hold the credits in the same transaction as this check."""
    error = None
    if budget.hold_tenths > wallet_tenths:
        error = "insufficient_balance"
    elif budget.hold_tenths > daily_tenths:
        error = "daily_credit_limit"

    available_for_output = min(wallet_tenths, daily_tenths) - budget.input_tokens * UNCACHED_INPUT_TENTHS
    output_limit = min(MAX_OUTPUT_TOKENS, available_for_output // OUTPUT_TENTHS)
    return Admission(error, output_limit if output_limit >= MIN_OUTPUT_TOKENS else None)


class UsageOutsideReservation(ValueError):
    """The supplier usage cannot be charged under the admitted request."""


def settlement_tenths(budget: RequestBudget, usage: Usage) -> int:
    if (
        usage.input_tokens > budget.input_tokens
        or usage.cached_input_tokens > usage.input_tokens
        or usage.output_tokens > budget.max_output_tokens
    ):
        raise UsageOutsideReservation("confirmed usage exceeds the request's reserved bounds")

    return (
        (usage.input_tokens - usage.cached_input_tokens) * UNCACHED_INPUT_TENTHS
        + usage.cached_input_tokens * CACHED_INPUT_TENTHS
        + usage.output_tokens * OUTPUT_TENTHS
    )


def format_credits(tenths: int) -> str:
    whole, fraction = divmod(tenths, 10)
    return f"{whole}.{fraction}"
