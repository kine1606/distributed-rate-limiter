"""Responses API contract adapter for bounded internal validation."""

from contextlib import asynccontextmanager

import httpx

from .credits import MODEL_ID, RequestBudget, Usage
from .fake_provider import Completion, GenerationUncertain, ProviderUnavailable


# The provider refused these before generating, so the holds can be released at once.
REJECTED = {400, 401, 403, 404, 413, 422, 429}


@asynccontextmanager
async def open_responses(key: str):
    if not key:
        raise ValueError("set TOKEN_API_PROVIDER_KEY to the key of a bounded test project")
    # The gateway applies its own shorter deadline.
    async with httpx.AsyncClient(
        base_url="https://api.openai.com", headers={"Authorization": f"Bearer {key}"}, timeout=60,
    ) as client:
        yield ResponsesProvider(client)


class ResponsesProvider:
    """The caller owns the HTTP client and credentials."""

    model = MODEL_ID
    settings_version = "responses-standard-text-v1"

    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    def payload(self, text: str) -> dict:
        return {"model": self.model, "input": text}

    async def count(self, text: str) -> int:
        try:
            response = await self.client.post("/v1/responses/input_tokens", json=self.payload(text))
            response.raise_for_status()
            count = response.json()["input_tokens"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise ProviderUnavailable from None
        if type(count) is not int or count <= 0:
            raise ProviderUnavailable
        return count

    async def generate(self, text: str, budget: RequestBudget) -> Completion:
        payload = {
            **self.payload(text), "max_output_tokens": budget.max_output_tokens,
            "service_tier": "default", "store": False, "truncation": "disabled",
            "prompt_cache_options": {"mode": "explicit"},
            # Reasoning is billed as output and can use up a small output cap before any text appears.
            "reasoning": {"effort": "none"},
        }
        try:
            # Do not replay a generation POST when receipt by the provider is ambiguous.
            response = await self.client.post("/v1/responses", json=payload)
        except httpx.HTTPError:
            raise GenerationUncertain from None
        request_id = response.headers.get("x-request-id")
        if response.status_code in REJECTED:
            raise ProviderUnavailable
        try:
            response.raise_for_status()
            body = response.json()
            response_id = body.get("id")
            reported = body.get("usage")
        except (httpx.HTTPError, ValueError, AttributeError):
            raise GenerationUncertain(request_id) from None
        response_id = response_id if isinstance(response_id, str) else None
        if reported is None or body.get("status") not in ("completed", "incomplete"):
            raise GenerationUncertain(request_id, response_id)

        try:
            details = reported["input_tokens_details"]
            usage = Usage(
                input_tokens=reported["input_tokens"], cached_input_tokens=details["cached_tokens"],
                output_tokens=reported["output_tokens"],
            )
            if (type(details.get("cache_write_tokens")) is not int or details["cache_write_tokens"] != 0
                    or body.get("model") != self.model or body.get("service_tier") != "default"):
                raise ValueError("unverified pricing or cache writes")
            counted = usage.input_tokens + usage.output_tokens
            total = reported.get("total_tokens", counted)
            reasoning = (reported.get("output_tokens_details") or {}).get("reasoning_tokens", 0)
            if (type(total) is not int or total != counted or type(reasoning) is not int
                    or not 0 <= reasoning <= usage.output_tokens or usage.cached_input_tokens > usage.input_tokens
                    or body.get("tools")):
                raise ValueError("provider usage breakdown does not match the admitted text request")
            blocks = []
            for output in body["output"]:
                if output["type"] == "reasoning":
                    continue
                if output["type"] != "message":
                    raise ValueError("unexpected output feature")
                for part in output["content"]:
                    if part["type"] == "output_text":
                        blocks.append(part["text"])
                    elif part["type"] != "refusal":
                        raise ValueError("unexpected content feature")
            completion = "\n".join(blocks)
            completion.encode("utf-8")
        except (KeyError, TypeError, AttributeError, ValueError):
            return Completion("", None, True, request_id, response_id)
        return Completion(completion, usage, False, request_id, response_id)
