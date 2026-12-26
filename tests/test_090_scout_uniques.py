"""Tests for the 0.9.0 work: poe2scout cross-check extended from
currency to uniques.

Verified live 2026-12-26: the uniques endpoint takes one category per
call — weapon, armour, accessory, jewel, flask, map, sanctum
(Category=uniques returns zero rows) — and prices come back in Chaos
when referenceCurrency=chaos is passed. The default Ex unit clamps
every price below 1 Ex to exactly 1 (57 of 96 accessory uniques), so
fetch_uniques() returns Chaos prices and the caller converts.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import httpx

from poe2_market_ml.data.scout import (
    CACHE_CATEGORY,
    UNIQUE_CATEGORIES,
    UNIQUES_CACHE_CATEGORY,
    Poe2ScoutClient,
    parse_uniques_page,
)
from poe2_market_ml.data.storage import MarketDatabase

LEAGUE = "Conquerors of Wraeclast"


def _db():
    return MarketDatabase(Path(tempfile.mkdtemp()) / "t.db")


class UniquesTests(unittest.TestCase):
    LEAGUES = [{"Value": LEAGUE, "ShortName": "conquerors",
                "IsCurrent": True, "DivinePrice": 317.5}]
    # Prices in Chaos, as the live endpoint returns them with
    # referenceCurrency=chaos. Names use the live shape: Text is the
    # full "Name BaseType", Name is the unique name alone.
    PAGE_1 = {"CurrentPage": 1, "Pages": 1, "Total": 2, "Items": [
        {"ApiId": "polcirkeln", "Text": "Polcirkeln Sapphire Ring",
         "Name": "Polcirkeln", "CurrentPrice": 0.0633, "CurrentQuantity": 10108},
        {"ApiId": "astramentis", "Text": "Astramentis Stellar Amulet",
         "Name": "Astramentis", "CurrentPrice": 24.43, "CurrentQuantity": 300},
    ]}

    def _transport(self, pages=None, status=200):
        pages = pages if pages is not None else {1: self.PAGE_1}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/Leagues"):
                return httpx.Response(200, json=self.LEAGUES)
            if request.url.path.endswith("/Uniques/ByCategory"):
                return httpx.Response(status, json=pages[1])
            raise AssertionError(f"unexpected path: {request.url.path}")

        return httpx.MockTransport(handler)

    def _client(self, db, transport):
        return Poe2ScoutClient(db, transport=transport, sleep=lambda s: None)

    def test_parse_uniques_page_keys_text_and_name(self):
        prices, pages = parse_uniques_page(self.PAGE_1)
        self.assertEqual(prices, {
            "Polcirkeln Sapphire Ring": 0.0633, "Polcirkeln": 0.0633,
            "Astramentis Stellar Amulet": 24.43, "Astramentis": 24.43,
        })
        self.assertEqual(pages, 1)

    def test_parse_uniques_page_skips_bad_rows(self):
        payload = {"Pages": 1, "Items": [
            {"Text": "Good", "Name": "Good", "CurrentPrice": 5.0},
            {"Text": None, "Name": None, "CurrentPrice": 5.0},
            {"CurrentPrice": 5.0},
            {"Text": "Zero", "CurrentPrice": 0},
            {"Text": "Negative", "CurrentPrice": -3.0},
            {"Text": "Not a number", "CurrentPrice": "n/a"},
            "not a dict",
        ]}
        self.assertEqual(parse_uniques_page(payload), ({"Good": 5.0}, 1))
        self.assertEqual(parse_uniques_page(None), ({}, 0))
        self.assertEqual(parse_uniques_page({"Items": "nope"}), ({}, 0))

    def test_fetch_uniques_asks_all_categories_in_chaos(self):
        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/Leagues"):
                return httpx.Response(200, json=self.LEAGUES)
            seen.append((request.url.params["Category"],
                         request.url.params.get("referenceCurrency")))
            return httpx.Response(200, json=self.PAGE_1)

        db = _db()
        client = self._client(db, httpx.MockTransport(handler))
        prices = client.fetch_uniques(LEAGUE)
        self.assertEqual([c for c, _ in seen], list(UNIQUE_CATEGORIES))
        self.assertTrue(all(ref == "chaos" for _, ref in seen))
        # Same two uniques from every category, keyed by Text and Name.
        self.assertEqual(prices["Polcirkeln"], 0.0633)
        self.assertEqual(prices["Astramentis Stellar Amulet"], 24.43)

    def test_fetch_uniques_http_error_returns_empty(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/Leagues"):
                return httpx.Response(200, json=self.LEAGUES)
            return httpx.Response(500, json={})

        db = _db()
        client = self._client(db, httpx.MockTransport(handler))
        self.assertEqual(client.fetch_uniques(LEAGUE), {})

    def test_fetch_uniques_bad_json_returns_empty(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/Leagues"):
                return httpx.Response(200, json=self.LEAGUES)
            return httpx.Response(200, content=b"not json")

        db = _db()
        client = self._client(db, httpx.MockTransport(handler))
        self.assertEqual(client.fetch_uniques(LEAGUE), {})

    def test_fetch_uniques_unknown_league_returns_empty(self):
        db = _db()
        client = self._client(db, self._transport())
        self.assertEqual(client.fetch_uniques("Made Up League"), {})

    def test_fetch_uniques_uses_cache_second_time(self):
        db = _db()
        client = self._client(db, self._transport())
        client.fetch_uniques(LEAGUE)
        calls = {"n": 0}

        def counting(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            raise httpx.ConnectError("must not be called", request=request)

        client2 = self._client(db, httpx.MockTransport(counting))
        self.assertEqual(client2.fetch_uniques(LEAGUE)["Polcirkeln"], 0.0633)
        self.assertEqual(calls["n"], 0)

    def test_currency_and_uniques_caches_do_not_overwrite_each_other(self):
        currency_page = {"CurrentPage": 1, "Pages": 1, "Total": 1, "Items": [
            {"ApiId": "chaos", "Text": "Chaos Orb", "CurrentPrice": 13.3,
             "CurrentQuantity": 100},
        ]}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/Leagues"):
                return httpx.Response(200, json=self.LEAGUES)
            if request.url.path.endswith("/Currencies/ByCategory"):
                return httpx.Response(200, json=currency_page)
            return httpx.Response(200, json=self.PAGE_1)

        db = _db()
        client = self._client(db, httpx.MockTransport(handler))
        self.assertEqual(client.fetch_currency(LEAGUE), {"Chaos Orb": 13.3})
        self.assertEqual(client.fetch_uniques(LEAGUE)["Polcirkeln"], 0.0633)

        # Each cache row still holds its own items, per uniques category.
        currency_cached = db.get_cached(LEAGUE, CACHE_CATEGORY)
        self.assertIsNotNone(currency_cached)
        self.assertEqual([i["Text"] for i in currency_cached["Items"]], ["Chaos Orb"])
        for category in UNIQUE_CATEGORIES:
            cached = db.get_cached(LEAGUE, f"{UNIQUES_CACHE_CATEGORY}:{category}")
            self.assertIsNotNone(cached, category)
            self.assertIn("Polcirkeln", [i["Text"] for i in cached["Items"]])

        # Both are served from cache with no network at all.
        def failing(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("must not be called", request=request)

        client2 = self._client(db, httpx.MockTransport(failing))
        self.assertEqual(client2.fetch_currency(LEAGUE), {"Chaos Orb": 13.3})
        self.assertEqual(client2.fetch_uniques(LEAGUE)["Polcirkeln"], 0.0633)


if __name__ == "__main__":
    unittest.main()
