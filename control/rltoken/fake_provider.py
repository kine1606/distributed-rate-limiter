"""Deterministic local substitute for counting and generating a text response."""

import asyncio
from dataclasses import dataclass
from typing import Literal

from .credits import RequestBudget, Usage


FakeOutcome = Literal["ok", "count_error", "failed", "uncertain"]
OUTCOMES = {"ok", "count_error", "failed", "uncertain"}


class ProviderUnavailable(Exception):
    """The mock provider returned a definite failure with no usage."""


class GenerationUncertain(Exception):
    """The mock accepted a request but completion is unknown."""

    def __init__(self, request_id: str | None = None, response_id: str | None = None):
        self.request_id = request_id
        self.response_id = response_id


@dataclass(frozen=True)
class Completion:
    text: str
    usage: Usage | None
    invalid_usage: bool = False
    provider_request_id: str | None = None
    provider_response_id: str | None = None


class FakeProvider:
    model = "local-fake"
    settings_version = "mock-v1"

    def __init__(
        self, outcome: FakeOutcome = "ok", delay: float = 0, *,
        input_count: int | None = None, cached_input: int = 0,
        output: str = "This response came from the local fake model.",
    ):
        if outcome not in OUTCOMES or not 0 <= delay < float("inf"):
            raise ValueError("mock outcome or delay is invalid")
        if (input_count is not None and input_count < 1) or cached_input < 0:
            raise ValueError("mock input count and cached input are invalid")
        self.outcome = outcome
        self.delay = delay
        self.input_count = input_count
        self.cached_input = cached_input
        self.output_words = output.split()
        self.count_calls = 0
        self.generation_calls = 0

    def input_tokens(self, text: str) -> int:
        return self.input_count if self.input_count is not None else len(text.split())

    async def count(self, text: str) -> int:
        self.count_calls += 1
        if self.outcome == "count_error":
            raise ProviderUnavailable
        return self.input_tokens(text)

    async def generate(self, text: str, budget: RequestBudget) -> Completion:
        self.generation_calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.outcome == "failed":
            raise ProviderUnavailable
        if self.outcome == "uncertain":
            raise GenerationUncertain
        words = self.output_words[:budget.max_output_tokens]
        input_tokens = self.input_tokens(text)
        return Completion(" ".join(words), Usage(
            input_tokens=input_tokens, cached_input_tokens=min(self.cached_input, input_tokens),
            output_tokens=len(words),
        ))
