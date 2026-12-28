"""Compare counted and billed tokens on three small real requests. This spends a little real money."""

import argparse
import asyncio
import json
import os

from .credits import RequestBudget, settlement_tenths
from .fake_provider import GenerationUncertain, ProviderUnavailable
from .ledger import NANOS_PER_TENTH
from .responses_provider import open_responses


OUTPUT_CAP = 64
INPUTS = (
    "Reply with one short sentence about the sea.",
    "Hãy tóm tắt trong một câu: cà phê sữa đá là thức uống quen thuộc ở Việt Nam.",
    "Summarize this in one sentence. " + "The parcel left the warehouse on Monday and arrived on Thursday. " * 120,
)


async def check(provider) -> dict:
    results = []
    for text in INPUTS:
        try:
            budget = RequestBudget(input_tokens=await provider.count(text), max_output_tokens=OUTPUT_CAP)
            done = await provider.generate(text, budget)
        except (ProviderUnavailable, GenerationUncertain) as error:
            results.append({"ok": False, "error": type(error).__name__})
            # A refused key or an unclear result would repeat, so stop spending.
            break
        result = {"provider_request_id": done.provider_request_id, "provider_response_id": done.provider_response_id,
                  "counted_input_tokens": budget.input_tokens}
        if done.usage is None:
            # The adapter found another tier, a cache write or a breakdown that does not add up.
            results.append({"ok": False, "error": "usage_not_accepted", **result})
            break
        results.append({
            "ok": done.usage.input_tokens == budget.input_tokens and bool(done.text.strip()), **result,
            **done.usage.model_dump(), "cost_usd_nanos": settlement_tenths(budget, done.usage) * NANOS_PER_TENTH,
        })
    return {"ok": len(results) == len(INPUTS) and all(result["ok"] for result in results), "model": provider.model,
            "cost_usd_nanos": sum(result.get("cost_usd_nanos", 0) for result in results), "requests": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spend", action="store_true", required=True, help="confirm the cost, under $0.001 in total")
    parser.parse_args()

    async def run():
        async with open_responses(os.environ.get("TOKEN_API_PROVIDER_KEY", "")) as provider:
            return await check(provider)

    try:
        result = asyncio.run(run())
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["ok"] else 1)


if __name__ == "__main__":
    main()
