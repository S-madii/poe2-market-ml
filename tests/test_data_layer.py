"""Tests for the fetcher (parallel + retry + cache fallback), storage helpers and ML feature building."""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import httpx
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from poe2_market_ml.data import fetcher as fetcher_mod
from poe2_market_ml.data.fetcher import EXCHANGE_CATEGORIES, MarketData, PoeNinjaFetcher
from poe2_market_ml.data.storage import MarketDatabase
from poe2_market_ml.domain.ml_engine import CATEGORY_FEATURES, WINDOW, PriceForecaster, _feature_matrix, _features
from poe2_market_ml.data.fetcher import MarketItem


def make_item(iid: str, name: str, cat: str, ex: float, vol: float = 10.0) -> MarketItem:
    return MarketItem(iid, name, cat, ex / 250.0, ex, ex / 12.0, vol, "exalted", ex, 0.0, [0.0, 1.0, 2.0])


def _payload(category: str) -> dict:
    if category == "Currency":
        return {
            "items": [{"id": "exalted", "name": "Exalted Orb"}, {"id": "chaos", "name": "Chaos Orb"},
                      {"id": "divine", "name": "Divine Orb"}],
            "lines": [
                {"id": "exalted", "primaryValue": 0.005, "volumePrimaryValue": 100},
                {"id": "chaos", "primaryValue": 0.05, "volumePrimaryValue": 50,
                 "sparkline": {"totalChange": 2.0, "data": [0, 1, 2]}},
                {"id": "divine", "primaryValue": 1.0, "volumePrimaryValue": 500},
            ],
        }
    return {"items": [{"id": f"{category}-x", "name": f"{category} X"}],
            "lines": [{"id": f"{category}-x", "primaryValue": 0.01, "volumePrimaryValue": 1}]}


def _db() -> MarketDatabase:
    return MarketDatabase(Path(tempfile.mkdtemp()) / "t.db")


class FetcherTests(unittest.TestCase):
    def test_fetches_all_categories_in_parallel_and_parses(self) -> None:
        calls: list[str] = []
        lock = threading.Lock()

        def handler(request: httpx.Request) -> httpx.Response:
            cat = request.url.params["type"]
            with lock:
                calls.append(cat)
            return httpx.Response(200, json=_payload(cat))

        db = _db()
        data = PoeNinjaFetcher(db, transport=httpx.MockTransport(handler)).fetch_all("Standard")
        self.assertTrue(data.from_network)
        self.assertEqual(sorted(calls), sorted(EXCHANGE_CATEGORIES))
        self.assertEqual(data.errors, [])
        # rates derived from Currency payload; chaos = 10 Ex
        self.assertAlmostEqual(data.rates["exalts_per_chaos"], 10.0)
        self.assertAlmostEqual(data.by_id["chaos"].exalt_value, 10.0)
        # categories keep their canonical order
        cats_in_order = list(dict.fromkeys(it.category for it in data.items))
        self.assertEqual(cats_in_order, EXCHANGE_CATEGORIES)
        self.assertIsNotNone(db.last_snapshot_time("Standard"))

        # second call is served from the cache without touching the network
        calls.clear()
        again = PoeNinjaFetcher(db, transport=httpx.MockTransport(handler)).fetch_all("Standard")
        self.assertEqual(calls, [])
        self.assertFalse(again.from_network)
        self.assertEqual(len(again.items), len(data.items))

    def test_retries_transient_errors(self) -> None:
        attempts: dict[str, int] = {}
        lock = threading.Lock()

        def handler(request: httpx.Request) -> httpx.Response:
            cat = request.url.params["type"]
            with lock:
                attempts[cat] = attempts.get(cat, 0) + 1
                n = attempts[cat]
            if cat == "Runes" and n == 1:
                return httpx.Response(503)
            if cat == "Essences" and n == 1:
                raise httpx.ConnectTimeout("boom", request=request)
            return httpx.Response(200, json=_payload(cat))

        sleeps: list[float] = []
        data = PoeNinjaFetcher(_db(), transport=httpx.MockTransport(handler), sleep=sleeps.append).fetch_all("Standard")
        self.assertEqual(data.errors, [])
        self.assertEqual(attempts["Runes"], 2)
        self.assertEqual(attempts["Essences"], 2)
        self.assertEqual(len(sleeps), 2)
        self.assertIn("Runes-x", data.by_id)

    def test_non_retryable_error_falls_back_to_stale_cache(self) -> None:
        db = _db()
        ok = httpx.MockTransport(lambda r: httpx.Response(200, json=_payload(r.url.params["type"])))
        PoeNinjaFetcher(db, transport=ok).fetch_all("Standard")

        calls = []

        def broken(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return httpx.Response(404)

        data = PoeNinjaFetcher(db, transport=httpx.MockTransport(broken), sleep=lambda _: None).fetch_all(
            "Standard", force_refresh=True)
        self.assertEqual(len(calls), len(EXCHANGE_CATEGORIES))  # 404 is not retried
        self.assertEqual(len(data.errors), len(EXCHANGE_CATEGORIES))
        self.assertFalse(data.from_network)
        self.assertIn("chaos", data.by_id)  # stale cache still served

    def test_retry_after_header_is_respected_and_capped(self) -> None:
        resp = httpx.Response(429, headers={"Retry-After": "120"})
        self.assertEqual(fetcher_mod._retry_delay(0, resp), fetcher_mod.MAX_RETRY_AFTER_SECONDS)
        self.assertEqual(fetcher_mod._retry_delay(0, httpx.Response(429, headers={"Retry-After": "2"})), 2.0)
        self.assertGreater(fetcher_mod._retry_delay(1, None), fetcher_mod._retry_delay(0, None))

    def test_by_id_is_cached(self) -> None:
        md = MarketData(items=[make_item("a", "A", "Currency", 1.0)], rates={}, from_network=False, errors=[])
        self.assertIs(md.by_id, md.by_id)


class StorageTests(unittest.TestCase):
    def test_add_to_stash_is_atomic_and_keeps_keep_qty(self) -> None:
        db = _db()
        db.add_to_stash("L", "chaos", "Chaos Orb", 5)
        db.upsert_stash("L", "chaos", "Chaos Orb", 5, keep_qty=2)
        db.add_to_stash("L", "chaos", "Chaos Orb", 3)
        db.add_to_stash("L", "chaos", "Chaos Orb", -100)
        (e,) = db.get_stash("L")
        self.assertEqual((e.qty, e.keep_qty), (0, 2))

    def test_add_to_stash_concurrent_increments(self) -> None:
        db = _db()
        threads = [threading.Thread(target=lambda: [db.add_to_stash("L", "x", "X", 1) for _ in range(10)])
                   for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(db.get_stash("L")[0].qty, 40)

    def test_bulk_keep_helpers(self) -> None:
        db = _db()
        db.upsert_stash("L", "a", "A", 3)
        db.upsert_stash("L", "b", "B", 10)
        changed = db.set_keep_many("L", {"a": 5, "b": 4, "missing": 1})
        self.assertEqual(changed, 2)
        keep = {e.item_id: e.keep_qty for e in db.get_stash("L")}
        self.assertEqual(keep, {"a": 3, "b": 4})  # clamped to qty
        self.assertEqual(db.reset_keep("L"), 2)
        self.assertTrue(all(e.keep_qty == 0 for e in db.get_stash("L")))

    def test_add_to_shopping_increments(self) -> None:
        db = _db()
        db.add_to_shopping("L", "a", "A")
        db.add_to_shopping("L", "a", "A", 4)
        self.assertEqual(db.get_shopping_list("L")[0].qty, 5)

    def test_daily_closes_take_last_value_per_day(self) -> None:
        db = _db()
        day = 86400
        base = 1_700_000_000 - (1_700_000_000 % day)
        rows = [  # (ts, item, value)
            (base + 100, "a", 1.0), (base + 5000, "a", 2.0),
            (base + day + 10, "a", 3.0),
            (base + 2 * day + 10, "a", 4.0), (base + 2 * day + 900, "a", 5.0),
            (base + 50, "b", 9.0),
            (base + 60, "c", 7.0),
        ]
        with db._connect() as conn:
            conn.executemany(
                "INSERT INTO snapshots (fetched_at, league, category, item_id, name, primary_value, exalt_value,"
                " chaos_value, volume_divine, total_change_7d, sparkline_json) VALUES (?, ?, 'C', ?, ?, ?, 0, 0, 0, 0, '[]')",
                [(ts, "L" if iid != "c" else "Other", iid, iid, v) for ts, iid, v in rows],
            )
        closes = db.get_daily_closes("L")
        self.assertEqual(closes, {"a": [2.0, 3.0, 5.0], "b": [9.0]})

    def test_cache_many_roundtrip_and_ttl(self) -> None:
        db = _db()
        db.save_cache_many("L", {"Currency": {"lines": [1]}, "Runes": {"lines": [2]}})
        got = db.get_cached_many("L", ["Currency", "Runes", "Breach"])
        self.assertEqual(set(got), {"Currency", "Runes"})
        self.assertEqual(got["Runes"][1], {"lines": [2]})
        self.assertEqual(db.get_cached("L", "Currency"), {"lines": [1]})
        with mock.patch("poe2_market_ml.data.storage.time.time", return_value=time.time() + db.cache_ttl + 5):
            self.assertIsNone(db.get_cached("L", "Currency"))


class ModelTests(unittest.TestCase):
    def test_feature_matrix_matches_single_window(self) -> None:
        it = make_item("a", "A", "Currency", 3.0, vol=7.0)
        windows = np.array([[0.1, -0.2, 0.9], [0.0, 0.0, -0.7]])
        mat = _feature_matrix(windows, it)
        self.assertEqual(mat.shape, (2, WINDOW + 10 + len(CATEGORY_FEATURES)))
        for row, w in zip(mat, windows):
            np.testing.assert_allclose(row, _features(w.tolist(), it))
        self.assertAlmostEqual(mat[0, 2], 0.6)  # clipped to TARGET_CLIP

    def test_train_on_synthetic_history_produces_forecasts(self) -> None:
        rng = np.random.default_rng(0)
        items, closes = [], {}
        for i in range(60):
            it = make_item(f"i{i}", f"Item {i}", "Currency", 1.0 + i, vol=5.0 + i)
            items.append(it)
            closes[it.item_id] = list(np.cumprod(1.0 + rng.normal(0, 0.05, 15)))
        fc = PriceForecaster()
        rep = fc.train(items, closes)
        self.assertTrue(rep.trained)
        self.assertEqual(rep.local_history_items, 60)
        self.assertEqual(rep.samples, 60 * (14 - WINDOW))
        self.assertEqual(set(fc.forecasts), {it.item_id for it in items})
        self.assertTrue(all(-0.35 <= v <= 0.35 for v in fc.forecasts.values()))


if __name__ == "__main__":
    unittest.main()
