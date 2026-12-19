"""Tests for the 0.3.0 upgrade: validity, reliability, new features.

Covers the paths added in REVIEW-2026-12-19.md: payload validation,
fallback-rate flagging, league validation, ML confidence / noise gate,
gold-fee labelling, alert history, snapshot retention, net worth, export,
drop-rules validation and corrupt-cache handling.
"""
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from poe2_market_ml.config import WORKER_TIMEOUT_SECONDS, is_known_league, validate_league
from poe2_market_ml.data.fetcher import (
    MarketData,
    MarketItem,
    PoeNinjaFetcher,
    compute_rates,
    parse_items,
    validate_payload,
)
from poe2_market_ml.data.storage import MarketDatabase, StashEntry
from poe2_market_ml.domain.act_mapper import validate_drop_rules
from poe2_market_ml.domain.exporter import export_rows, flip_rows, stash_rows
from poe2_market_ml.domain.ml_engine import PriceForecaster
from poe2_market_ml.domain.planner import GOLD_FEE_NOTE, compute_net_worth, find_flips


def _item(iid, name, cat, ex, vol=10.0, spark=None):
    return MarketItem(iid, name, cat, ex / 250.0, ex, ex / 12.0, vol,
                      "exalted", ex, 0.0, spark if spark is not None else [0.0, 1.0, 2.0])


def _db():
    return MarketDatabase(Path(tempfile.mkdtemp()) / "t.db")


class LeagueTests(unittest.TestCase):
    def test_validate_league(self):
        self.assertEqual(validate_league("  Conquerors of Wraeclast "), "Conquerors of Wraeclast")
        self.assertTrue(is_known_league("Standard"))
        self.assertFalse(is_known_league("Made Up League"))
        for bad in ("", "a", "League; rm -rf /", 'League" --x', "League\nX", "x" * 61):
            with self.assertRaises(ValueError, msg=bad):
                validate_league(bad)


class FetcherValidationTests(unittest.TestCase):
    def test_http_client_ignores_broken_no_proxy_env(self):
        # This VM's NO_PROXY contains bracketed IPv6 entries ([::1]) that
        # httpx's own env parsing rejects with "Invalid port: ':1]'".
        # The fetcher must build its client without tripping over them.
        import httpx

        from poe2_market_ml.data.fetcher import _http_client

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"lines": [], "items": []})

        with _http_client(httpx.MockTransport(handler)) as client:
            resp = client.get("https://poe.ninja/poe2/api/economy/exchange/current/overview")
        self.assertEqual(resp.status_code, 200)

    def test_validate_payload_rejects_bad_shapes(self):
        self.assertIsNone(validate_payload("Currency", "not a dict"))
        self.assertIsNone(validate_payload("Currency", {"lines": {"a": 1}}))
        self.assertIsNone(validate_payload("Currency", {"items": "nope"}))
        self.assertIsNotNone(validate_payload("Currency", {"lines": [], "items": []}))

    def test_parse_items_skips_malformed_lines_and_counts_them(self):
        raw = {"Currency": {
            "items": [{"id": "chaos", "name": "Chaos Orb"}],
            "lines": [
                {"id": "chaos", "primaryValue": 0.05},
                {"id": "bad", "primaryValue": "not-a-number"},
                "not a dict",
                {"id": "zero", "primaryValue": 0},
                {"id": "spark-bad", "primaryValue": 0.01,
                 "sparkline": {"data": [0, "oops", 2]}},
            ],
        }}
        rates, _, _ = compute_rates({"lines": [
            {"id": "exalted", "primaryValue": 0.005},
            {"id": "chaos", "primaryValue": 0.05},
        ]})
        items, dropped = parse_items(raw, rates)
        self.assertEqual({it.item_id for it in items}, {"chaos", "spark-bad"})
        self.assertGreaterEqual(dropped, 3)  # bad pv, non-dict line, zero pv, bad spark entry

    def test_compute_rates_flags_fallback_when_anchors_missing(self):
        rates, from_fallback, live = compute_rates({"lines": [{"id": "divine", "primaryValue": 1.0}]})
        self.assertTrue(from_fallback)
        self.assertFalse(live)
        rates, from_fallback, live = compute_rates({"lines": [
            {"id": "exalted", "primaryValue": 0.005},
            {"id": "chaos", "primaryValue": 0.05},
        ]})
        self.assertFalse(from_fallback)
        self.assertTrue(live)
        self.assertAlmostEqual(rates["exalts_per_chaos"], 10.0)


class StorageUpgradeTests(unittest.TestCase):
    def test_schema_version_and_integrity(self):
        db = _db()
        with db._connect() as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
        self.assertEqual(version, 2)
        self.assertTrue(db.integrity_check())

    def test_prune_snapshots_removes_old_rows(self):
        db = _db()
        now = 1_700_000_000
        with db._connect() as conn:
            conn.executemany(
                "INSERT INTO snapshots (fetched_at, league, category, item_id, name, primary_value,"
                " exalt_value, chaos_value, volume_divine, total_change_7d, sparkline_json)"
                " VALUES (?, 'L', 'C', 'a', 'A', 1, 1, 0, 0, 0, '[]')",
                [(now - 100 * 86400,), (now - 10 * 86400,)],
            )
        import poe2_market_ml.data.storage as st
        import time as _t
        real = _t.time
        try:
            _t.time = lambda: float(now)
            removed = db.prune_snapshots(retention_days=90)
        finally:
            _t.time = real
        self.assertEqual(removed, 1)

    def test_alert_history_roundtrip(self):
        db = _db()
        db.record_alert("L", "chaos", "Chaos Orb", "above", 10.0, 12.0)
        hist = db.get_alert_history("L")
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0].name, "Chaos Orb")
        self.assertAlmostEqual(hist[0].price_ex, 12.0)
        db.clear_alert_history("L")
        self.assertEqual(db.get_alert_history("L"), [])

    def test_watch_duplicate_guard(self):
        db = _db()
        self.assertTrue(db.add_watch("L", "chaos", "Chaos Orb", "above", 10.0))
        self.assertFalse(db.add_watch("L", "chaos", "Chaos Orb", "above", 11.0))
        self.assertEqual(len(db.get_watchlist("L")), 1)
        self.assertAlmostEqual(db.get_watchlist("L")[0].threshold_ex, 11.0)

    def test_net_worth_history(self):
        db = _db()
        db.record_net_worth("L", 100.0, 80.0, 20.0)
        db.record_net_worth("L", 101.0, 81.0, 20.0)  # within the hour: not recorded twice
        self.assertEqual(len(db.get_net_worth_history("L")), 1)

    def test_corrupt_cache_row_is_treated_as_missing(self):
        db = _db()
        with db._connect() as conn:
            conn.execute(
                "INSERT INTO api_cache (league, category, fetched_at, payload_json) VALUES ('L', 'Currency', ?, '{bad json')",
                (1_700_000_000,),
            )
        import time as _t
        real = _t.time
        try:
            _t.time = lambda: 1_700_000_100.0
            self.assertIsNone(db.get_cached("L", "Currency"))
        finally:
            _t.time = real


class MlQualityTests(unittest.TestCase):
    def _noise_items(self, n=60, days=15, seed=1):
        rng = np.random.default_rng(seed)
        items, closes = [], {}
        for i in range(n):
            it = _item(f"i{i}", f"Item {i}", "Currency", 1.0 + i, vol=5.0 + i)
            items.append(it)
            # Pure noise: no predictable structure at all.
            closes[it.item_id] = list(np.cumprod(1.0 + rng.normal(0, 0.05, days)))
        return items, closes

    def test_noise_history_is_not_useful(self):
        items, closes = self._noise_items()
        fc = PriceForecaster()
        rep = fc.train(items, closes)
        self.assertTrue(rep.trained)
        self.assertFalse(rep.useful)
        self.assertEqual(rep.confidence, "Moderate")  # enough history, still not useful
        self.assertEqual(rep.distinct_days, 15)
        self.assertEqual(len(rep.fold_maes), len(rep.fold_gains))

    def test_sparkline_only_history_is_limited_confidence(self):
        items = [_item(f"i{i}", f"Item {i}", "Currency", 1.0 + i, vol=5.0 + i,
                       spark=[0.0, 1.0, 2.0, 1.5, 3.0, 4.0, 5.0]) for i in range(80)]
        fc = PriceForecaster()
        rep = fc.train(items, {})
        self.assertEqual(rep.local_history_items, 0)
        self.assertEqual(rep.distinct_days, 0)
        self.assertIn("Limited", rep.confidence_note)


class PlannerExportTests(unittest.TestCase):
    def test_net_worth_breakdown(self):
        by_id = {
            "chaos": _item("chaos", "Chaos Orb", "Currency", 12.0, vol=500.0),
            "rune": _item("rune", "Greater Iron Rune", "Runes", 8.0, vol=100.0),
        }
        stash = [StashEntry("chaos", "Chaos Orb", 3, 1), StashEntry("rune", "Greater Iron Rune", 2, 0),
                 StashEntry("ghost", "Ghost Item", 5, 0)]
        nw = compute_net_worth(stash, by_id)
        self.assertAlmostEqual(nw.holdings_ex, 3 * 12 + 2 * 8)
        self.assertAlmostEqual(nw.protected_ex, 12.0)
        self.assertAlmostEqual(nw.sellable_ex, 2 * 12 + 2 * 8)
        self.assertEqual(nw.by_category["Currency"], 36.0)
        self.assertEqual(nw.unpriced, ["Ghost Item"])

    def test_gold_fee_is_labelled_an_estimate_not_deducted(self):
        self.assertIn("NOT deducted", GOLD_FEE_NOTE)
        self.assertIn("rough estimate", GOLD_FEE_NOTE)
        items = [_item("chance-shard", "Chance Shard", "Currency", 1.0, vol=5.0),
                 _item("chance", "Orb of Chance", "Currency", 12.0, vol=50.0)]
        flips = find_flips(items)
        self.assertTrue(all(f.est_gold_fee > 0 for f in flips))
        # Profit shown is still the raw price difference (gold not deducted).
        f = flips[0]
        self.assertAlmostEqual(f.profit_ex, f.revenue_ex - f.cost_ex)

    def test_export_csv_and_json_roundtrip(self):
        tmp = Path(tempfile.mkdtemp())
        rows, fields = stash_rows(
            [StashEntry("chaos", "Chaos Orb", 3, 1)],
            {"chaos": _item("chaos", "Chaos Orb", "Currency", 12.0)},
        )
        csv_path = export_rows(tmp / "stash.csv", rows, fields)
        self.assertIn("Chaos Orb", csv_path.read_text(encoding="utf-8"))
        json_path = export_rows(tmp / "stash.json", rows, fields)
        import json as _json
        self.assertEqual(_json.loads(json_path.read_text(encoding="utf-8"))[0]["qty"], 3)
        flip_rows_out, flip_fields = flip_rows(find_flips([
            _item("chance-shard", "Chance Shard", "Currency", 1.0, vol=5.0),
            _item("chance", "Orb of Chance", "Currency", 12.0, vol=50.0)]))
        self.assertTrue(flip_rows_out)
        self.assertIn("gold_fee_estimate", flip_fields)


class DropRulesTests(unittest.TestCase):
    def test_validate_drop_rules(self):
        import json
        from poe2_market_ml.domain.act_mapper import _RULES_PATH

        rules = json.loads(_RULES_PATH.read_text(encoding="utf-8"))
        validate_drop_rules(rules)  # shipped rules are valid
        bad = dict(rules)
        bad["acts"] = {"Act 1": [16, 1]}
        with self.assertRaises(ValueError):
            validate_drop_rules(bad)
        bad2 = dict(rules)
        del bad2["campaign_currency"]
        with self.assertRaises(ValueError):
            validate_drop_rules(bad2)


class StuckLoadingTests(unittest.TestCase):
    """0.3.1 stuck-loading fix: worker stage logging, cached fallback,
    empty fresh fetch must not overwrite good cache, watchdog timeout."""

    def _currency_payload(self):
        lines = [
            {"id": "exalted", "primaryValue": 0.004, "volumePrimaryValue": 100.0,
             "maxVolumeCurrency": "exalted", "maxVolumeRate": 1.0,
             "sparkline": {"data": [0.0, 1.0, 2.0], "totalChange": 2.0}},
            {"id": "chaos", "primaryValue": 0.048, "volumePrimaryValue": 500.0,
             "maxVolumeCurrency": "chaos", "maxVolumeRate": 1.0,
             "sparkline": {"data": [0.0, -1.0, 1.0], "totalChange": 1.0}},
        ]
        items = [
            {"id": "exalted", "name": "Exalted Orb", "image": ""},
            {"id": "chaos", "name": "Chaos Orb", "image": ""},
        ]
        return {"lines": lines, "items": items}

    def _seed_cache(self, db, league="L"):
        db.save_cache_many(league, {"Currency": self._currency_payload()})

    def _qt_app(self):
        from PySide6.QtCore import QCoreApplication
        app = QCoreApplication.instance()
        return app or QCoreApplication([])

    def test_cached_fallback_returns_items_without_network(self):
        from poe2_market_ml.worker import load_cached_market
        db = _db()
        self._seed_cache(db)
        market = load_cached_market(db, "L")
        self.assertIsNotNone(market)
        self.assertEqual(len(market.items), 2)
        self.assertFalse(market.from_network)
        self.assertTrue(market.rates_live)
        self.assertIn("cached", market.errors[0].lower())

    def test_cached_fallback_returns_none_when_cache_empty(self):
        from poe2_market_ml.worker import load_cached_market
        self.assertIsNone(load_cached_market(_db(), "L"))

    def test_worker_emits_failed_not_hangs_on_zero_items_with_no_cache(self):
        from poe2_market_ml.worker import DataWorker
        from unittest import mock
        self._qt_app()
        db = _db()
        empty = MarketData(items=[], rates={"exalt_div": 0.004, "chaos_div": 0.048,
                                           "exalts_per_divine": 250.0, "chaos_per_divine": 20.8,
                                           "exalts_per_chaos": 12.0},
                           from_network=True, errors=["Currency: HTTP 404"])
        fake = mock.Mock()
        fake.fetch_all.return_value = empty
        done, failed = [], []
        with mock.patch("poe2_market_ml.worker.PoeNinjaFetcher", return_value=fake):
            worker = DataWorker("L", force=True, seq=1)
            worker.done.connect(done.append)
            worker.failed.connect(failed.append)
            worker.run()  # run() directly: synchronous, no event loop needed
        self.assertEqual(done, [])
        self.assertEqual(len(failed), 1)
        self.assertIn("No data returned", failed[0])

    def test_worker_uses_cached_fallback_when_fresh_fetch_is_empty(self):
        from poe2_market_ml.worker import DataWorker
        from unittest import mock
        self._qt_app()
        db = _db()
        self._seed_cache(db)
        empty = MarketData(items=[], rates={"exalt_div": 0.004, "chaos_div": 0.048,
                                           "exalts_per_divine": 250.0, "chaos_per_divine": 20.8,
                                           "exalts_per_chaos": 12.0},
                           from_network=True, errors=["Currency: HTTP 404"])
        fake = mock.Mock()
        fake.fetch_all.return_value = empty
        done, failed = [], []
        # DataWorker creates its own MarketDatabase(); point it at the seeded
        # DB by patching the worker module's MarketDatabase too.
        with mock.patch("poe2_market_ml.worker.PoeNinjaFetcher", return_value=fake), \
                mock.patch("poe2_market_ml.worker.MarketDatabase", return_value=db):
            worker = DataWorker("L", force=True, seq=2)
            worker.done.connect(done.append)
            worker.failed.connect(failed.append)
            worker.run()
        self.assertEqual(failed, [])
        self.assertEqual(len(done), 1)
        self.assertEqual(len(done[0].market.items), 2)
        self.assertFalse(done[0].market.from_network)

    def test_worker_logs_each_stage(self):
        from poe2_market_ml.worker import DataWorker
        from unittest import mock
        self._qt_app()
        db = _db()
        self._seed_cache(db)
        rates, _fb, _live = compute_rates(self._currency_payload())
        market = MarketData(items=[_item("exalted", "Exalted Orb", "Currency", 250.0),
                                   _item("chaos", "Chaos Orb", "Currency", 12.0)],
                            rates=rates, from_network=False, errors=[])
        fake = mock.Mock()
        fake.fetch_all.return_value = market
        done = []
        with mock.patch("poe2_market_ml.worker.PoeNinjaFetcher", return_value=fake), \
                mock.patch("poe2_market_ml.worker.MarketDatabase", return_value=db), \
                self.assertLogs("poe2_market_ml.worker", level="INFO") as logs:
            worker = DataWorker("L", force=False, cache_only=True, seq=3)
            worker.done.connect(done.append)
            worker.run()
        self.assertEqual(len(done), 1)
        text = "\n".join(logs.output)
        for stage in ("worker #3 started", "fetch finished", "train finished", "emitting done"):
            self.assertIn(stage, text)

    def test_fetcher_does_not_overwrite_good_cache_with_empty_lines(self):
        import httpx
        db = _db()
        self._seed_cache(db, league="Test League")

        def handler(request):
            return httpx.Response(200, json={"lines": [], "items": []})

        fetcher = PoeNinjaFetcher(db, transport=httpx.MockTransport(handler))
        market = fetcher.fetch_all("Test League", force_refresh=True)
        # Stale cache survived the empty blip instead of being overwritten.
        self.assertEqual(len(market.items), 2)
        cached = db.get_cached_many("Test League", ["Currency"])
        self.assertEqual(len(cached["Currency"][1]["lines"]), 2)

    def test_watchdog_timeout_is_sixty_seconds(self):
        self.assertEqual(WORKER_TIMEOUT_SECONDS, 60)


if __name__ == "__main__":
    unittest.main()
