"""Sprint 0 fixtures for the public tariff and local accounting previews."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient
from pydantic import ValidationError

from rltoken.api import DEFAULT_CATALOG, create_app


class TokenApiTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(create_app(DEFAULT_CATALOG))
        self.addCleanup(self.client.close)

    def test_pricing_lists_only_published_packs_and_weighted_tariff(self):
        response = self.client.get("/v1/pricing")
        self.assertEqual(response.status_code, 200)
        pricing = response.json()
        self.assertEqual(
            pricing["credits_per_token"],
            {"uncached_input": "1.0", "cached_input": "0.1", "output": "5.0"},
        )
        self.assertEqual(len(pricing["packs"]), 1)
        pack = pricing["packs"][0]
        self.assertEqual((pack["package_id"], pack["version"]), ("standard", 1))
        self.assertEqual((pack["credits"], pack["amount_minor"], pack["currency"]), (10_000_000, 499, "USD"))
        self.assertEqual(pack["tariff_id"], pricing["tariff_id"])

    def test_config_changes_pack_sizes_and_prices_without_code_changes(self):
        catalog = json.loads(DEFAULT_CATALOG.read_text(encoding="utf-8"))
        standard, trial, small = catalog["packs"]
        standard["published"] = False
        catalog["packs"].append(dict(standard, version=2, credits=6_000_000, amount_minor=399, published=True))
        trial["published"] = True
        small.update(published=True, amount_minor=349)

        with TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.json"
            path.write_text(json.dumps(catalog), encoding="utf-8")
            with TestClient(create_app(path)) as client:
                packs = client.get("/v1/pricing").json()["packs"]

        self.assertEqual(
            [(p["package_id"], p["version"], p["credits"], p["amount_minor"]) for p in packs],
            [("trial", 1, 500_000, 100), ("small", 1, 2_000_000, 349), ("standard", 2, 6_000_000, 399)],
        )
        self.assertEqual(packs[0]["max_purchases_per_workspace"], 1)

    def test_catalog_rejects_ambiguous_versions(self):
        catalog = json.loads(DEFAULT_CATALOG.read_text(encoding="utf-8"))
        version = catalog["packs"][0]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.json"
            for newer in (version, dict(version, version=2)):
                catalog["packs"][-1] = newer
                path.write_text(json.dumps(catalog), encoding="utf-8")
                with self.subTest(version=newer["version"]), self.assertRaises(ValidationError):
                    create_app(path)

    def test_daily_limit_refuses_larger_request_and_offers_exact_fit(self):
        payload = {
            "input_tokens": 6_000,
            "max_output_tokens": 1_024,
            "wallet_available_tenths": 2_000_000,
            "daily_available_tenths": (10_000_000 - 9_990_000) * 10,
        }
        response = self.client.post("/sandbox/v1/admission", json=payload)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json(), {
            "allowed": False,
            "error": "daily_credit_limit",
            "credits_required": "11120.0",
            "wallet_credits_available": "200000.0",
            "daily_credits_available": "10000.0",
            "max_output_tokens_allowed": 800,
        })

        payload["max_output_tokens"] = 800
        response = self.client.post("/sandbox/v1/admission", json=payload)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["allowed"])
        self.assertEqual(response.json()["credits_required"], "10000.0")

    def test_wallet_error_takes_precedence_and_uses_both_limits_for_suggestion(self):
        payload = {
            "input_tokens": 10,
            "max_output_tokens": 100,
            "wallet_available_tenths": 3_000,
            "daily_available_tenths": 899,
        }
        response = self.client.post("/sandbox/v1/admission", json=payload)
        self.assertEqual(response.status_code, 402)
        self.assertEqual(response.json()["error"], "insufficient_balance")
        self.assertIsNone(response.json()["max_output_tokens_allowed"])

        payload["daily_available_tenths"] = 900
        response = self.client.post("/sandbox/v1/admission", json=payload)
        self.assertEqual(response.json()["max_output_tokens_allowed"], 16)

    def test_admission_rejects_unbounded_or_noninteger_inputs(self):
        request = {
            "input_tokens": 1_000,
            "max_output_tokens": 200,
            "wallet_available_tenths": 30_000,
            "daily_available_tenths": 30_000,
        }
        for change in (
            {"input_tokens": 200_000},
            {"max_output_tokens": 1_025},
            {"wallet_available_tenths": -1},
            {"daily_available_tenths": True},
            {"input_tokens": "1000"},
            {"unknown": 1},
        ):
            with self.subTest(change=change):
                response = self.client.post("/sandbox/v1/admission", json=request | change)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(), {"error": "invalid_request"})

    def test_settlement_releases_unused_credits_and_honors_cache_weight(self):
        response = self.client.post("/sandbox/v1/settlement", json={
            "input_tokens": 1_000,
            "max_output_tokens": 500,
            "usage": {"input_tokens": 1_000, "cached_input_tokens": 200, "output_tokens": 250},
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "credits_held": "3500.0",
            "credits_charged": "2070.0",
            "credits_released": "1430.0",
        })

        response = self.client.post("/sandbox/v1/settlement", json={
            "input_tokens": 1,
            "max_output_tokens": 16,
            "usage": {"input_tokens": 1, "cached_input_tokens": 1, "output_tokens": 0},
        })
        self.assertEqual(response.json()["credits_charged"], "0.1")
        self.assertEqual(response.json()["credits_released"], "80.9")

    def test_settlement_rejects_usage_outside_the_reservation(self):
        usage = {"input_tokens": 1_000, "cached_input_tokens": 0, "output_tokens": 250}
        for changed_usage in (
            {"input_tokens": 1_001},
            {"cached_input_tokens": 1_001},
            {"output_tokens": 501},
        ):
            with self.subTest(changed_usage=changed_usage):
                response = self.client.post("/sandbox/v1/settlement", json={
                    "input_tokens": 1_000,
                    "max_output_tokens": 500,
                    "usage": usage | changed_usage,
                })
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json(), {"error": "usage_outside_reservation"})
