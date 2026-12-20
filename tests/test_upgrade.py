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
        self.assertEqual(version, 3)  # 0.4.0: v3 adds the sales ledger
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
        for stage in ("worker #3 started", "fetch finished", "emitting done"):
            self.assertIn(stage, text)
        # 0.3.2: the data worker no longer trains — prices are emitted with
        # an untrained forecaster and MLWorker trains afterwards.
        self.assertFalse(done[0].forecaster.report.trained)
        self.assertNotIn("train finished", text)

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


class MlTrainSplitTests(unittest.TestCase):
    """0.3.2: prices must load even when ML training is slow or fails.

    The user's log stopped at "training model on 612 items" (fetch took
    0.0s, training 40s+ on their machine), so DataWorker no longer trains:
    it emits done with an untrained forecaster and MLWorker trains after.
    """

    def _qt_app(self):
        from PySide6.QtCore import QCoreApplication
        app = QCoreApplication.instance()
        return app or QCoreApplication([])

    def _spark_items(self, n=60):
        # Long sparklines so the synthetic history clears MIN_TRAIN_SAMPLES.
        return [_item(f"i{i}", f"Item {i}", "Currency", 1.0 + i, vol=5.0 + i,
                      spark=[float(x) for x in range(10)]) for i in range(n)]

    def test_data_worker_emits_done_with_untrained_forecaster(self):
        from poe2_market_ml.worker import DataWorker
        from unittest import mock
        self._qt_app()
        db = _db()
        rates, _fb, _live = compute_rates({
            "lines": [{"id": "exalted", "primaryValue": 0.004},
                      {"id": "chaos", "primaryValue": 0.048}], "items": []})
        market = MarketData(items=self._spark_items(3), rates=rates,
                            from_network=False, errors=[])
        fake = mock.Mock()
        fake.fetch_all.return_value = market
        done = []
        with mock.patch("poe2_market_ml.worker.PoeNinjaFetcher", return_value=fake), \
                mock.patch("poe2_market_ml.worker.MarketDatabase", return_value=db):
            worker = DataWorker("L", force=False, cache_only=True, seq=9)
            worker.done.connect(done.append)
            worker.run()
        self.assertEqual(len(done), 1)
        self.assertEqual(len(done[0].market.items), 3)
        self.assertFalse(done[0].forecaster.report.trained)
        self.assertIn("background", done[0].forecaster.report.note.lower())

    def test_ml_worker_trains_and_emits_trained(self):
        from poe2_market_ml.worker import MLWorker
        from unittest import mock
        self._qt_app()
        db = _db()
        trained, failed = [], []
        with mock.patch("poe2_market_ml.worker.MarketDatabase", return_value=db), \
                self.assertLogs("poe2_market_ml.worker", level="INFO") as logs:
            worker = MLWorker("L", self._spark_items(), seq=10)
            worker.trained.connect(trained.append)
            worker.failed.connect(failed.append)
            worker.run()
        self.assertEqual(failed, [])
        self.assertEqual(len(trained), 1)
        self.assertTrue(trained[0].report.trained)
        self.assertGreater(trained[0].report.samples, 200)
        text = "\n".join(logs.output)
        for stage in ("ml #10 started", "daily closes finished", "training model", "train finished"):
            self.assertIn(stage, text)

    def test_ml_worker_failure_does_not_block_data_load(self):
        from poe2_market_ml.worker import DataWorker, MLWorker
        from unittest import mock
        self._qt_app()
        db = _db()
        rates, _fb, _live = compute_rates({
            "lines": [{"id": "exalted", "primaryValue": 0.004},
                      {"id": "chaos", "primaryValue": 0.048}], "items": []})
        market = MarketData(items=self._spark_items(3), rates=rates,
                            from_network=False, errors=[])
        fake = mock.Mock()
        fake.fetch_all.return_value = market
        done = []
        with mock.patch("poe2_market_ml.worker.PoeNinjaFetcher", return_value=fake), \
                mock.patch("poe2_market_ml.worker.MarketDatabase", return_value=db):
            worker = DataWorker("L", force=False, cache_only=True, seq=11)
            worker.done.connect(done.append)
            worker.run()
        # Data load succeeded even though training is about to fail.
        self.assertEqual(len(done), 1)
        self.assertEqual(len(done[0].market.items), 3)
        # Training itself fails loudly on its own signal, not via the load.
        broken = mock.Mock()
        broken.train.side_effect = RuntimeError("sklearn exploded")
        trained, failed = [], []
        with mock.patch("poe2_market_ml.worker.MarketDatabase", return_value=db), \
                mock.patch("poe2_market_ml.worker.PriceForecaster", return_value=broken):
            ml = MLWorker("L", self._spark_items(3), seq=12)
            ml.trained.connect(trained.append)
            ml.failed.connect(failed.append)
            ml.run()
        self.assertEqual(trained, [])
        self.assertEqual(len(failed), 1)
        self.assertIn("RuntimeError", failed[0])

    def test_ml_enabled_env_flag(self):
        import os
        from unittest import mock
        from poe2_market_ml.config import ML_TRAIN_TIMEOUT_SECONDS, ml_enabled
        self.assertEqual(ML_TRAIN_TIMEOUT_SECONDS, 120)
        with mock.patch.dict(os.environ, {"POE2_ML": "off"}):
            self.assertFalse(ml_enabled())
        with mock.patch.dict(os.environ, {"POE2_ML": "0"}):
            self.assertFalse(ml_enabled())
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("POE2_ML", None)
            self.assertTrue(ml_enabled())

    def test_get_daily_closes_counts_and_daily_index_exists(self):
        db = _db()
        day = 86400
        base = 1_700_000_000 - (1_700_000_000 % day)
        with db._connect() as conn:
            conn.executemany(
                "INSERT INTO snapshots (fetched_at, league, category, item_id, name, primary_value, exalt_value,"
                " chaos_value, volume_divine, total_change_7d, sparkline_json) VALUES (?, ?, 'C', ?, ?, ?, 0, 0, 0, 0, '[]')",
                [(base + 100, "L", "a", "a", 1.0), (base + 5000, "L", "a", "a", 2.0),
                 (base + day + 10, "L", "a", "a", 3.0),
                 (base + 50, "L", "b", "b", 9.0)],
            )
            idx = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_snapshots_daily'"
            ).fetchone()
        self.assertIsNotNone(idx)
        self.assertEqual(db.get_daily_closes("L"), {"a": [2.0, 3.0], "b": [9.0]})

    def test_train_truncates_long_local_history(self):
        fc = PriceForecaster()
        items = [_item("a", "A", "Currency", 3.0)]
        closes = {"a": [1.0 + 0.01 * i for i in range(100)]}
        series = fc._series(items, closes)
        # 60 closes kept -> 59 daily returns, not 99.
        self.assertEqual(len(series["a"]), 59)


class StashSortTests(unittest.TestCase):
    """0.3.2: the stash list had no sorting, unlike Advisor/Flip/Buy.
    Sorting is on the underlying entries (re-rendered), never
    QTableWidget.sortItems() moving the Qty/Keep spinboxes around."""

    def _entries(self):
        from poe2_market_ml.data.storage import StashEntry
        return [
            StashEntry("chaos", "Chaos Orb", 10, 0),
            StashEntry("exalted", "Exalted Orb", 1, 0),
            StashEntry("divine", "Divine Orb", 2, 1),
        ]

    def test_sort_by_total_descending_highest_first(self):
        from PySide6.QtCore import Qt
        from poe2_market_ml.main import sort_stash_entries
        prices = {"chaos": 14.0, "exalted": 1.0, "divine": 308.0}
        out = sort_stash_entries(self._entries(), prices, {}, 4, Qt.DescendingOrder)
        self.assertEqual([e.item_id for e in out], ["divine", "chaos", "exalted"])

    def test_sort_by_item_ascending_is_alphabetical(self):
        from PySide6.QtCore import Qt
        from poe2_market_ml.main import sort_stash_entries
        out = sort_stash_entries(self._entries(), {}, {}, 0, Qt.AscendingOrder)
        self.assertEqual([e.name for e in out], ["Chaos Orb", "Divine Orb", "Exalted Orb"])

    def test_sort_by_qty_and_forecast(self):
        from PySide6.QtCore import Qt
        from poe2_market_ml.main import sort_stash_entries
        out = sort_stash_entries(self._entries(), {}, {"chaos": 5.0, "exalted": -3.0, "divine": 1.0},
                                 5, Qt.DescendingOrder)
        self.assertEqual([e.item_id for e in out], ["chaos", "divine", "exalted"])
        out = sort_stash_entries(self._entries(), {}, {}, 1, Qt.AscendingOrder)
        self.assertEqual([e.item_id for e in out], ["exalted", "divine", "chaos"])

    def test_sort_does_not_mutate_or_mix_entries(self):
        from PySide6.QtCore import Qt
        from poe2_market_ml.main import sort_stash_entries
        entries = self._entries()
        out = sort_stash_entries(entries, {"chaos": 14.0, "exalted": 1.0, "divine": 308.0},
                                 {}, 4, Qt.DescendingOrder)
        # Original list untouched, and qty/keep travel with their item.
        self.assertEqual([e.item_id for e in entries], ["chaos", "exalted", "divine"])
        by_id = {e.item_id: e for e in out}
        self.assertEqual((by_id["divine"].qty, by_id["divine"].keep_qty), (2, 1))
        self.assertEqual((by_id["chaos"].qty, by_id["chaos"].keep_qty), (10, 0))


class AdvisorLayoutTests(unittest.TestCase):
    """0.3.2 layout fix: item names elided ("Soul Core of Qu…") because
    ResizeToContents numeric columns squeezed the stretch column, the
    detail panel was fixed at 360px, and sorting by Signal left ranks
    reading 11, 12, 13, 23 … with no explanation."""

    def _qt_app(self):
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        return app or QApplication([])

    def _advisor_view(self):
        from PySide6.QtWidgets import QHeaderView
        from poe2_market_ml.ui.tabs import make_view
        from poe2_market_ml.ui.widgets import Col, RowModel
        self._qt_app()
        cols = [Col("rank", "#", "num"), Col("name", "Item", "name"),
                Col("action", "Signal", "badge"), Col("ex", "Ex", "num"),
                Col("chaos", "Ch", "num"), Col("spark", "7d", "spark"),
                Col("chg", "7d %", "num"), Col("fc", "24h", "num"),
                Col("liq", "Liq", "num"), Col("units", "Goal", "num")]
        model = RowModel(cols)
        view, _proxy = make_view(
            model, spark_cols=(5,), badge_cols=(2,), rank_col=0,
            fixed_widths={0: 40, 2: 92, 3: 64, 4: 64, 6: 78, 7: 72, 8: 52, 9: 68})
        return view, model

    def test_item_column_stretches_and_compact_columns_are_fixed(self):
        from PySide6.QtWidgets import QHeaderView
        view, _model = self._advisor_view()
        hdr = view.horizontalHeader()
        self.assertEqual(hdr.sectionResizeMode(1), QHeaderView.Stretch)
        for col, width in {0: 40, 3: 64, 6: 78, 7: 72, 8: 52, 9: 68}.items():
            self.assertEqual(hdr.sectionResizeMode(col), QHeaderView.Fixed)
            self.assertEqual(view.columnWidth(col), width)
        # Fixed columns total 594px, so at a 1280px window the stretch
        # Item column gets ~270px — enough for "Uncut Spirit Gem (Level 14)".
        fixed_total = sum(view.columnWidth(c) for c in (0, 2, 3, 4, 5, 6, 7, 8, 9))
        self.assertLessEqual(fixed_total, 600)

    def test_rank_delegate_shows_position_in_current_sort(self):
        from poe2_market_ml.ui.widgets import RankDelegate
        view, model = self._advisor_view()
        model.set_rows([
            {"rank": 11, "name": "A", "action": "FAST SELL", "ex": 1.0, "chaos": 1.0,
             "spark": [], "chg": 0.0, "fc": 0.0, "liq": 50, "units": 1.0},
            {"rank": 2, "name": "B", "action": "STEADY", "ex": 1.0, "chaos": 1.0,
             "spark": [], "chg": 0.0, "fc": 0.0, "liq": 50, "units": 1.0},
        ])
        delegate = view.itemDelegateForColumn(0)
        self.assertIsInstance(delegate, RankDelegate)
        proxy = view.model()
        # Visual row 0 shows "1" even though its stored rank is 11.
        self.assertEqual(delegate.display_text(proxy.index(0, 0)), "1")
        self.assertEqual(delegate.display_text(proxy.index(1, 0)), "2")


class WindowFitTests(unittest.TestCase):
    """0.3.3: the window opened at 1380x860 with a layout-driven minimum
    of ~1198x1039 (the detail panel alone needed ~695px tall), so on a
    1366x768 screen it was taller than the screen, the status bar and the
    detail panel's chart/buttons were off-screen, and Qt refused to shrink
    it. The window must now start small, shrink to 1000x600, and every
    tab's below-the-fold content must be reachable by scrolling."""

    def _window(self):
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        from poe2_market_ml.main import MainWindow
        win = MainWindow()
        win.show()
        QApplication.processEvents()
        return app, win

    def test_window_shrinks_to_1000x600_and_fits_1366x768(self):
        from PySide6.QtWidgets import QApplication
        app, win = self._window()
        try:
            self.assertEqual((win.minimumWidth(), win.minimumHeight()), (1000, 600))
            for width, height in ((1366, 768), (1280, 800), (1000, 600)):
                win.resize(width, height)
                QApplication.processEvents()
                self.assertEqual((win.width(), win.height()), (width, height),
                                 f"window refused to shrink to {width}x{height}")
                self.assertLessEqual(win.statusBar().geometry().bottom(), win.height(),
                                     "status bar below the window bottom")
        finally:
            win.close()

    def test_detail_buttons_reachable_by_scrolling_at_1366x768(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QApplication, QPushButton, QScrollArea
        app, win = self._window()
        try:
            win.resize(1366, 768)
            # Wait for the (async, cached) market load and the debounced
            # context refresh: both rebuild the detail panel, so checking
            # scroll reachability before they land races the layout.
            import time as _time
            _deadline = _time.monotonic() + 10.0
            while win.market is None and _time.monotonic() < _deadline:
                QApplication.processEvents()
                _time.sleep(0.05)
            QApplication.processEvents()
            _time.sleep(0.3)
            QApplication.processEvents()
            win.adv_view.selectRow(0)
            QApplication.processEvents()
            self.assertIsInstance(win.det_scroll, QScrollArea)
            bar = win.det_scroll.verticalScrollBar()
            self.assertGreater(bar.maximum(), 0,
                               "detail panel should scroll at 768px height")
            bar.setValue(bar.maximum())
            QApplication.processEvents()
            vp = win.det_scroll.viewport()
            for b in win.det_scroll.findChildren(QPushButton):
                if b.text() not in ("Add to stash", "Watch", "Copy"):
                    continue
                p = b.mapTo(vp, QPoint(0, 0))
                self.assertGreaterEqual(p.y(), 0, f"{b.text()} above viewport")
                self.assertLessEqual(p.y() + b.height(), vp.height(),
                                     f"{b.text()} still below the fold after scrolling")
        finally:
            win.close()

    def test_settings_tab_scrolls(self):
        from PySide6.QtWidgets import QApplication, QScrollArea
        app, win = self._window()
        try:
            win.resize(1366, 768)
            win.tabs.setCurrentIndex(7)  # 0.4.0: Profit tab is 6, Settings is 7
            QApplication.processEvents()
            tab = win.tabs.widget(7)
            self.assertIsInstance(tab, QScrollArea)
            self.assertGreater(tab.verticalScrollBar().maximum(), 0,
                               "settings content (~780px) must scroll at 768px height")
        finally:
            win.close()


class ClosesPerformanceTests(unittest.TestCase):
    """0.3.3: get_daily_closes() took 29.9s on the user's machine (56.9s
    reproduced here on a 20,196-row DB) for 1,224 returned rows. EXPLAIN
    showed the JOIN re-scanning the ~1,200-row GROUP BY subquery for
    every snapshot row (``SCAN last``). The rewrite is a window function
    (~0.02s), and MLWorker skips the query entirely when < 8 days of
    local history exist — _series() only uses closes with len >= 8."""

    def _seed_snapshots(self, db, days: int, items: int = 20, pulls_per_day: int = 4):
        import time as _time
        day = 86400
        # Align to UTC midnight so `days` seeded days are exactly `days`
        # distinct calendar days (an unaligned base straddles an extra date).
        base = (int(_time.time()) // day) * day - days * day
        rows = []
        for d in range(days):
            for p in range(pulls_per_day):
                ts = base + d * day + p * 3600
                for i in range(items):
                    rows.append((ts, "L", f"item-{i}", f"Item {i}", 1.0 + i + d * 0.01))
        with db._connect() as conn:
            conn.executemany(
                "INSERT INTO snapshots (fetched_at, league, category, item_id, name, primary_value, exalt_value,"
                " chaos_value, volume_divine, total_change_7d, sparkline_json) VALUES (?, ?, 'C', ?, ?, ?, 0, 0, 0, 0, '[]')",
                rows,
            )
        return rows

    def test_window_query_matches_old_join_result(self):
        db = _db()
        day = 86400
        base = 1_700_000_000 - (1_700_000_000 % day)
        with db._connect() as conn:
            conn.executemany(
                "INSERT INTO snapshots (fetched_at, league, category, item_id, name, primary_value, exalt_value,"
                " chaos_value, volume_divine, total_change_7d, sparkline_json) VALUES (?, ?, 'C', ?, ?, ?, 0, 0, 0, 0, '[]')",
                [(base + 100, "L", "a", "a", 1.0), (base + 5000, "L", "a", "a", 2.0),
                 (base + day + 10, "L", "a", "a", 3.0),
                 (base + 2 * day + 10, "L", "a", "a", 4.0), (base + 2 * day + 900, "L", "a", "a", 5.0),
                 (base + 50, "L", "b", "b", 9.0)],
            )
            old = conn.execute(
                "SELECT s.item_id, date(s.fetched_at, 'unixepoch') AS d, s.primary_value"
                " FROM snapshots AS s JOIN (SELECT item_id, MAX(id) AS last_id FROM snapshots"
                " WHERE league = ? GROUP BY item_id, date(fetched_at, 'unixepoch')) AS last"
                " ON s.id = last.last_id WHERE s.league = ? ORDER BY s.item_id, s.fetched_at, s.id",
                ("L", "L"),
            ).fetchall()
        self.assertEqual(db.get_daily_closes("L"), {"a": [2.0, 3.0, 5.0], "b": [9.0]})
        self.assertEqual([(r[0], r[2]) for r in old],
                         [("a", 2.0), ("a", 3.0), ("a", 5.0), ("b", 9.0)])

    def test_short_history_skips_closes_query_in_ml_worker(self):
        # 2 days of history: distinct days < 8, so MLWorker must not call
        # get_daily_closes at all — its result would be thrown away by _series.
        from unittest import mock
        from PySide6.QtCore import QCoreApplication
        from poe2_market_ml.worker import MLWorker
        app = QCoreApplication.instance() or QCoreApplication([])
        db = _db()
        self._seed_snapshots(db, days=2, items=5)
        self.assertEqual(db.snapshot_distinct_days("L"), 2)
        items = [_item(f"item-{i}", f"Item {i}", "Currency", 1.0,
                       spark=[float(x) for x in range(10)]) for i in range(60)]
        trained, failed = [], []
        with mock.patch("poe2_market_ml.worker.MarketDatabase", return_value=db), \
                mock.patch.object(db, "get_daily_closes",
                                  side_effect=AssertionError("slow query must not run")), \
                self.assertLogs("poe2_market_ml.worker", level="INFO") as logs:
            ml = MLWorker("L", items, seq=99)
            ml.trained.connect(trained.append)
            ml.failed.connect(failed.append)
            ml.run()
        self.assertEqual(failed, [])
        self.assertEqual(len(trained), 1)
        self.assertEqual(trained[0].report.local_history_items, 0)
        self.assertIn("skipping daily closes", "\n".join(logs.output))

    def test_closes_fast_and_correct_on_realistic_db(self):
        import time as _time
        db = _db()
        # User's shape: 33 pulls over ~1.5 days, 612 items = 20,196 rows.
        import time as _t
        # Aligned to UTC midnight: 33 hourly pulls span exactly 2 days.
        base = (int(_t.time()) // 86400) * 86400 - 86400
        rows = []
        for pull in range(33):
            ts = base + pull * 3600
            for i in range(612):
                rows.append((ts, "L", f"item-{i}", f"Item {i}", 1.0))
        with db._connect() as conn:
            conn.executemany(
                "INSERT INTO snapshots (fetched_at, league, category, item_id, name, primary_value, exalt_value,"
                " chaos_value, volume_divine, total_change_7d, sparkline_json) VALUES (?, ?, 'C', ?, ?, ?, 0, 0, 0, 0, '[]')",
                rows,
            )
        self.assertEqual(db.snapshot_distinct_days("L"), 2)
        t0 = _time.monotonic()
        out = db.get_daily_closes("L")
        elapsed = _time.monotonic() - t0
        self.assertEqual(len(out), 612)
        self.assertEqual(sum(len(v) for v in out.values()), 1224)
        self.assertLess(elapsed, 5.0, f"get_daily_closes took {elapsed:.1f}s on 20k rows")

    def test_long_history_closes_still_returned(self):
        db = _db()
        self._seed_snapshots(db, days=10, items=5)
        self.assertEqual(db.snapshot_distinct_days("L"), 10)
        out = db.get_daily_closes("L")
        self.assertEqual(len(out), 5)
        self.assertTrue(all(len(v) == 10 for v in out.values()))


class FmtPctTests(unittest.TestCase):
    """0.3.3: '+1106.0%' truncated to '+1106....' in the 7d % column."""

    def test_large_values_drop_the_decimal(self):
        from poe2_market_ml.ui.widgets import fmt_pct
        self.assertEqual(fmt_pct(1106.0), "+1106%")
        self.assertEqual(fmt_pct(692.4), "+692%")
        self.assertEqual(fmt_pct(-1106.0), "-1106%")

    def test_small_values_keep_one_decimal(self):
        from poe2_market_ml.ui.widgets import fmt_pct
        self.assertEqual(fmt_pct(-25.4), "-25.4%")
        self.assertEqual(fmt_pct(0.0), "+0.0%")
        self.assertEqual(fmt_pct(None), "")



class LedgerTests(unittest.TestCase):
    """0.4.0: realised-profit ledger — profit only where cost is known."""

    def test_add_sale_and_totals(self):
        from poe2_market_ml.domain.ledger import summarize_sales
        db = _db()
        db.add_sale("L", "chaos", "Chaos Orb", "Currency", 10, 14.0, 12.0, sold_at=1700000000)
        db.add_sale("L", "chaos", "Chaos Orb", "Currency", 5, 14.0, None, sold_at=1700003600)  # unknown cost
        db.add_sale("L", "divine", "Divine Orb", "Currency", 1, 300.0, 0.0, sold_at=1700007200)  # farmed free
        sales = db.get_sales("L")
        self.assertEqual(len(sales), 3)
        summary = summarize_sales(sales)
        self.assertAlmostEqual(summary.revenue_ex, 10*14 + 5*14 + 300)
        # Profit: (14-12)*10 + (300-0)*1 = 320; unknown-cost sale contributes revenue only.
        self.assertAlmostEqual(summary.profit_ex, 320.0)
        self.assertEqual(summary.profit_known_sales, 2)
        self.assertEqual(summary.unknown_cost_sales, 1)
        self.assertEqual(summary.by_category["Currency"]["sales"], 3)

    def test_unknown_cost_is_not_zero_profit(self):
        from poe2_market_ml.domain.ledger import summarize_sales
        db = _db()
        db.add_sale("L", "chaos", "Chaos Orb", "Currency", 2, 14.0, None)
        self.assertIsNone(db.get_sales("L")[0].profit_ex)
        self.assertAlmostEqual(summarize_sales(db.get_sales("L")).profit_ex, 0.0)
        self.assertEqual(summarize_sales(db.get_sales("L")).unknown_cost_sales, 1)

    def test_sale_validation_and_delete(self):
        db = _db()
        with self.assertRaises(ValueError):
            db.add_sale("L", "chaos", "Chaos Orb", "Currency", 0, 14.0, 12.0)
        with self.assertRaises(ValueError):
            db.add_sale("L", "chaos", "Chaos Orb", "Currency", 1, -1.0, 12.0)
        sid = db.add_sale("L", "chaos", "Chaos Orb", "Currency", 1, 14.0, 12.0)
        db.delete_sale(sid)
        self.assertEqual(db.get_sales("L"), [])

    def test_migration_v2_to_v3_keeps_existing_data(self):
        # A v2 DB (no sales_ledger table) must migrate in place, keeping stash.
        db = _db()
        db.upsert_stash("L", "chaos", "Chaos Orb", 3)
        with db._connect() as conn:
            conn.execute("DROP TABLE sales_ledger")
            conn.execute("PRAGMA user_version = 2")
        db2 = MarketDatabase(db.db_path)
        self.assertEqual(len(db2.get_stash("L")), 1)
        sid = db2.add_sale("L", "chaos", "Chaos Orb", "Currency", 1, 14.0, 12.0)
        self.assertGreater(sid, 0)

    def test_ledger_export_roundtrip(self):
        from poe2_market_ml.domain.exporter import export_rows, ledger_rows
        db = _db()
        db.add_sale("L", "chaos", "Chaos Orb", "Currency", 2, 14.0, None, sold_at=1700000000)
        rows, fields = ledger_rows(db.get_sales("L"))
        self.assertEqual(rows[0]["profit_ex"], "")  # unknown cost -> blank, not 0
        self.assertEqual(rows[0]["revenue_ex"], 28.0)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "ledger.csv"
            export_rows(path, rows, fields)
            self.assertIn("Chaos Orb", path.read_text())


class FlipRankingTests(unittest.TestCase):
    """0.4.0: flips ranked by profit after costs, with thresholds and stale demotion."""

    def _flips(self, **kw):
        items = [
            _item("chance-shard", "Chance Shard", "Currency", 1.0, vol=100.0),
            _item("chance", "Orb of Chance", "Currency", 12.0, vol=100.0),
            _item("trans-shard", "Transmutation Shard", "Currency", 0.1, vol=100.0),
            _item("trans", "Orb of Transmutation", "Currency", 0.5, vol=100.0),
        ]
        return find_flips(items, **kw)

    def test_profit_spread_and_per_hour_fields(self):
        flips = self._flips()
        shard = next(f for f in flips if f.output == "1× Orb of Chance")
        self.assertAlmostEqual(shard.profit_ex, 2.0)
        self.assertAlmostEqual(shard.spread_pct, 20.0)
        self.assertAlmostEqual(shard.buy_ex, 10.0)
        self.assertAlmostEqual(shard.sell_ex, 12.0)
        self.assertIsNotNone(shard.per_hour_ex)  # volume supports an estimate
        self.assertGreater(shard.per_hour_ex, 0)

    def test_thin_volume_flip_is_hidden(self):
        items = [_item("chance-shard", "Chance Shard", "Currency", 1.0, vol=0.01),
                 _item("chance", "Orb of Chance", "Currency", 12.0, vol=0.01)]
        self.assertEqual(find_flips(items, min_volume_divine=0.5), [])
        # Same flip shows when the volume threshold is lowered (liquidity
        # threshold lowered too — with vol 0.01 the liquidity score is ~3).
        self.assertEqual(len(find_flips(items, min_volume_divine=0.0, min_liquidity=0.0)), 1)

    def test_low_liquidity_flip_is_hidden(self):
        items = [_item("chance-shard", "Chance Shard", "Currency", 1.0, vol=0.01),
                 _item("chance", "Orb of Chance", "Currency", 12.0, vol=0.01)]
        self.assertEqual(find_flips(items, min_liquidity=90.0), [])

    def test_stale_price_is_demoted_not_hidden(self):
        import time as _t
        now = _t.time()
        ages = {"Currency": int(now - 7200)}  # 2h old
        flips = self._flips(category_ages=ages, now=now)
        shard = next(f for f in flips if f.output == "1× Orb of Chance")
        self.assertTrue(shard.stale)
        self.assertIn("Stale", shard.confidence)
        # A fresh-price flip outranks the identical stale one.
        fresh = self._flips(category_ages={"Currency": int(now)}, now=now)
        self.assertGreater(fresh[0].rank_score, flips[0].rank_score)

    def test_gamble_is_demoted_vs_sure_flip(self):
        # Same profit, same liquidity: a sure shard flip must outrank a gamble.
        from poe2_market_ml.domain.planner import Flip
        sure = Flip("Shards", "r", "10× X", "1× Y", 10.0, 12.0, 50.0, "High")
        gamble = Flip("Essence reroll (gamble)", "r", "3× X", "1× Y", 10.0, 12.0, 50.0, "Low",
                      is_gamble=True)
        self.assertGreater(sure.rank_score, gamble.rank_score)


class FarmAdviceTests(unittest.TestCase):
    """0.4.0: per-act farm advice — where it drops, and why it ranks there."""

    def test_where_to_get_names_the_act(self):
        from poe2_market_ml.domain.act_mapper import where_to_get
        it = _item("chaos", "Chaos Orb", "Currency", 14.0)
        where = where_to_get(it, "Act 2 (Lv 17–32)", 20)
        self.assertIn("Act 2 (Lv 17–32)", where)
        self.assertIn("Drop (Act 2+)", where)

    def test_unknown_drop_source_stays_unknown(self):
        from poe2_market_ml.domain.act_mapper import where_to_get
        it = _item("x", "Weird Fragment", "Fragments", 5.0)
        self.assertIn("Unknown", where_to_get(it, "Act 4 (Lv 46–54)", 53))

    def test_ranking_explains_itself_and_ignores_forecast_when_not_useful(self):
        from poe2_market_ml.domain.ml_engine import PriceForecaster, rank_for_stage
        fc = PriceForecaster()  # untrained, useful=False
        items = [_item("chaos", "Chaos Orb", "Currency", 14.0, vol=500.0),
                 _item("divine", "Divine Orb", "Currency", 300.0, vol=50.0)]
        recs = rank_for_stage(items, fc, "Act 2 (Lv 17–32)", 20, "Exalted Orb", 50.0,
                              {"exalts_per_chaos": 12.0})
        self.assertTrue(recs)
        for r in recs:
            self.assertIn("Ex ·", r.farm_line)
            self.assertIn("liquidity", r.farm_line)
            self.assertIn("drop realism", r.farm_line)
            self.assertTrue(r.where)
        # Ranking with a (useless) forecast present must equal ranking
        # with forecast_pct forced to 0 — i.e. it does not depend on it.
        self.assertEqual([r.item.item_id for r in recs],
                         [r.item.item_id for r in rank_for_stage(items, PriceForecaster(),
                                                                  "Act 2 (Lv 17–32)", 20, "Exalted Orb", 50.0,
                                                                  {"exalts_per_chaos": 12.0})])

    def test_perfect_jeweller_drop_rule_exists(self):
        from poe2_market_ml.domain.act_mapper import evaluate_for_stage
        it = _item("perfect-jeweller", "Perfect Jeweller's Orb", "Currency", 100.0)
        prof = evaluate_for_stage(it, "Endgame Maps (Lv 75+)", 80)
        self.assertGreater(prof.farm_weight, 0.0)


class InPlaceUpdateTests(unittest.TestCase):
    """0.4.0: RowModel.update_rows — in-place when the set is unchanged."""

    def test_update_in_place_when_same_items_same_order(self):
        from poe2_market_ml.ui.widgets import Col, RowModel
        m = RowModel([Col("name", "Item", "name"), Col("ex", "Ex", "num")])
        m.set_rows([{"name": "A", "ex": 1.0}, {"name": "B", "ex": 2.0}])
        self.assertTrue(m.update_rows([{"name": "A", "ex": 1.5}, {"name": "B", "ex": 2.5}]))
        self.assertEqual(m.rows[0]["ex"], 1.5)

    def test_falls_back_when_items_change(self):
        from poe2_market_ml.ui.widgets import Col, RowModel
        m = RowModel([Col("name", "Item", "name"), Col("ex", "Ex", "num")])
        m.set_rows([{"name": "A", "ex": 1.0}])
        self.assertFalse(m.update_rows([{"name": "A", "ex": 1.0}, {"name": "C", "ex": 3.0}]))
        self.assertFalse(m.update_rows([{"name": "B", "ex": 1.0}]))


if __name__ == "__main__":
    unittest.main()
