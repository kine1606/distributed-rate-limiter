"""Offline Responses API contract with no outbound calls."""

import json
import unittest

import httpx

from rltoken.credits import MODEL_ID, RequestBudget, settlement_tenths
from rltoken.fake_provider import GenerationUncertain, ProviderUnavailable
from rltoken.responses_provider import ResponsesProvider


class ResponsesProviderTest(unittest.IsolatedAsyncioTestCase):
    def fixture(self):
        return {
            "id": "resp_mock", "model": MODEL_ID, "service_tier": "default", "status": "completed",
            "output": [{"type": "reasoning"}, {"type": "message", "content": [
                {"type": "output_text", "text": "One mock response."},
            ]}],
            "usage": {
                "input_tokens": 1_000, "input_tokens_details": {"cached_tokens": 200, "cache_write_tokens": 0},
                "output_tokens": 250, "output_tokens_details": {"reasoning_tokens": 100},
            },
        }

    async def test_counts_and_generates_same_input_with_bounded_settings(self):
        calls = []

        def fixture(request):
            calls.append((request.url.path, json.loads(request.content)))
            if request.url.path.endswith("/input_tokens"):
                return httpx.Response(200, json={"input_tokens": 1000})
            return httpx.Response(200, json=self.fixture(), headers={"x-request-id": "req_mock"})

        async with httpx.AsyncClient(base_url="https://test.invalid", transport=httpx.MockTransport(fixture)) as client:
            provider = ResponsesProvider(client)
            budget = RequestBudget(input_tokens=await provider.count("one fixture"), max_output_tokens=500)
            result = await provider.generate("one fixture", budget)
        self.assertEqual(calls[0], ("/v1/responses/input_tokens", {"model": MODEL_ID, "input": "one fixture"}))
        path, generation = calls[1]
        self.assertEqual(path, "/v1/responses")
        self.assertEqual(generation, calls[0][1] | {
            "max_output_tokens": 500, "service_tier": "default", "store": False, "truncation": "disabled",
            "prompt_cache_options": {"mode": "explicit"},
        })
        self.assertEqual(result.provider_request_id, "req_mock")
        self.assertEqual(result.provider_response_id, "resp_mock")
        self.assertEqual(settlement_tenths(budget, result.usage), 20_700)

    async def test_cache_write_and_unexpected_tier_are_rejected(self):
        for tier, writes in (("default", 32), ("priority", 0)):
            with self.subTest(tier=tier, writes=writes):
                fixture = self.fixture()
                fixture["service_tier"] = tier
                fixture["usage"]["input_tokens_details"]["cache_write_tokens"] = writes
                transport = httpx.MockTransport(lambda request: httpx.Response(200, json=fixture))
                async with httpx.AsyncClient(base_url="https://test.invalid", transport=transport) as client:
                    result = await ResponsesProvider(client).generate(
                        "test", RequestBudget(input_tokens=1000, max_output_tokens=500),
                    )
                self.assertTrue(result.invalid_usage)
                self.assertIsNone(result.usage)

    async def test_errors_do_not_retry_generation(self):
        calls = []

        def fail(request):
            calls.append(request.url.path)
            return httpx.Response(503, headers={"x-request-id": "req_unknown"})

        async with httpx.AsyncClient(base_url="https://test.invalid", transport=httpx.MockTransport(fail)) as client:
            provider = ResponsesProvider(client)
            with self.assertRaises(ProviderUnavailable):
                await provider.count("test")
            with self.assertRaises(GenerationUncertain) as exc:
                await provider.generate("test", RequestBudget(input_tokens=3, max_output_tokens=50))
        self.assertEqual(exc.exception.request_id, "req_unknown")
        self.assertEqual(calls, ["/v1/responses/input_tokens", "/v1/responses"])

    async def test_provider_rejection_is_a_definite_failure_with_no_usage(self):
        for status, error in ((400, ProviderUnavailable), (401, ProviderUnavailable), (429, ProviderUnavailable),
                              (408, GenerationUncertain), (409, GenerationUncertain), (500, GenerationUncertain)):
            with self.subTest(status=status):
                transport = httpx.MockTransport(lambda request: httpx.Response(status))
                async with httpx.AsyncClient(base_url="https://test.invalid", transport=transport) as client:
                    with self.assertRaises(error):
                        await ResponsesProvider(client).generate(
                            "test", RequestBudget(input_tokens=3, max_output_tokens=50),
                        )

    async def test_rejects_inconsistent_provider_usage_breakdown(self):
        for fields in ({"total_tokens": 1001}, {"output_tokens_details": {"reasoning_tokens": 251}},
                       {"input_tokens_details": {"cached_tokens": 1001, "cache_write_tokens": 0}}):
            with self.subTest(fields=fields):
                fixture = self.fixture()
                fixture["usage"].update(fields)
                transport = httpx.MockTransport(lambda request: httpx.Response(200, json=fixture))
                async with httpx.AsyncClient(base_url="https://test.invalid", transport=transport) as client:
                    result = await ResponsesProvider(client).generate(
                        "test", RequestBudget(input_tokens=1000, max_output_tokens=500),
                    )
                self.assertTrue(result.invalid_usage)
                self.assertIsNone(result.usage)
