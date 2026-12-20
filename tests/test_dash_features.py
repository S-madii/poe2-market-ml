"""Tests for the 0.6.0 work: chart indicators, market map, portfolio,
24h-change alerts, poe2scout cross-check, and the parchment theme."""
import datetime
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import httpx

from poe2_market_ml.data.fetcher import MarketItem
from poe2_market_ml.data.scout import (
    Poe2ScoutClient,
    parse_currency_page,
    parse_leagues,
)
from poe2_market_ml.data.storage import MarketDatabase
from poe2_market_ml.domain.indicators import (
    bollinger,
    build_daily_ohlc,
    moving_average,
    rsi,
)
from poe2_market_ml.domain.marketmap import tile_color, treemap_tiles
from poe2_market_ml.domain.planner import check_watchlist
from poe2_market_ml.domain.portfolio import value_portfolio


def _db():
    return MarketDatabase(Path(tempfile.mkdtemp()) / "t.db")


def _item(iid, name, cat, ex, vol=10.0, change=0.0, spark=None):
    return MarketItem(iid, name, cat, ex / 250.0, ex, ex / 12.0, vol,
                      "exalted", ex, change, spark if spark is not None else [0.0, 1.0, 2.0])


class IndicatorTests(unittest.TestCase):
    def test_ohlc_from_snapshots(self):
        # Three points on one day, two on the next.
        day1 = int(datetime.datetime(2026, 12, 18, 10, tzinfo=datetime.timezone.utc).timestamp())
        day2 = int(datetime.datetime(2026, 12, 19, 10, tzinfo=datetime.timezone.utc).timestamp())
        hist = [(day1, 10.0), (day1 + 3600, 12.0), (day1 + 7200, 11.0),
                (day2, 11.0), (day2 + 3600, 9.0)]
        candles = build_daily_ohlc(hist)
        self.assertEqual(len(candles), 2)
        self.assertEqual(candles[0], ("2026-12-18", 10.0, 12.0, 10.0, 11.0))
        self.assertEqual(candles[1], ("2026-12-19", 11.0, 11.0, 9.0, 9.0))

    def test_ohlc_backfill_day_uses_previous_close_as_open(self):
        day1 = int(datetime.datetime(2026, 12, 18, 10, tzinfo=datetime.timezone.utc).timestamp())
        candles = build_daily_ohlc([(day1, 10.0)], {"2026-12-19": 12.0})
        self.assertEqual(candles[1], ("2026-12-19", 10.0, 12.0, 10.0, 12.0))

    def test_ohlc_live_day_wins_over_backfill(self):
        day1 = int(datetime.datetime(2026, 12, 18, 10, tzinfo=datetime.timezone.utc).timestamp())
        candles = build_daily_ohlc([(day1, 10.0), (day1 + 3600, 11.0)], {"2026-12-18": 99.0})
        self.assertEqual(candles[0][4], 11.0)

    def test_moving_average(self):
        self.assertEqual(moving_average([1, 2, 3, 4, 5], 3), [(2, 2.0), (3, 3.0), (4, 4.0)])
        self.assertEqual(moving_average([1, 2], 3), [])

    def test_bollinger_flat_series_has_zero_band(self):
        upper, lower = bollinger([10, 10, 10, 10, 10], 5)
        self.assertEqual(upper, [(4, 10.0)])
        self.assertEqual(lower, [(4, 10.0)])

    def test_bollinger_widens_with_volatility(self):
        upper, lower = bollinger([10, 20, 10, 20, 10], 5)
        self.assertGreater(upper[0][1], 14.0)
        self.assertLess(lower[0][1], 14.0)

    def test_rsi_all_up_is_100(self):
        self.assertEqual(rsi([10, 11, 12, 13, 14, 15, 16, 17], 7), 100.0)

    def test_rsi_all_down_is_0(self):
        self.assertEqual(rsi([17, 16, 15, 14, 13, 12, 11, 10], 7), 0.0)

    def test_rsi_needs_period_plus_one_points(self):
        self.assertIsNone(rsi([10, 11, 12], 7))
        self.assertIsNotNone(rsi([10, 11, 12, 13, 14, 15, 16, 17], 7))

    def test_rsi_flat_is_neutral(self):
        self.assertEqual(rsi([10, 10, 10, 10, 10, 10, 10, 10], 7), 50.0)


class MarketMapTests(unittest.TestCase):
    def test_tiles_sorted_by_volume_largest_first(self):
        items = [_item("a", "A", "Currency", 1, vol=5), _item("b", "B", "Currency", 1, vol=50),
                 _item("c", "C", "Currency", 1, vol=20), _item("d", "D", "Runes", 1, vol=999)]
        tiles = treemap_tiles(items, "Currency")
        self.assertEqual([t.item.item_id for t in tiles], ["b", "c", "a"])
        self.assertEqual(tiles[0].size_rank, 0)
        self.assertGreaterEqual(tiles[-1].size_rank, tiles[0].size_rank)

    def test_tiles_skip_zero_volume(self):
        items = [_item("a", "A", "Currency", 1, vol=0), _item("b", "B", "Currency", 1, vol=3)]
        self.assertEqual([t.item.item_id for t in treemap_tiles(items, "Currency")], ["b"])

    def test_tile_color_bands(self):
        self.assertEqual(tile_color(5.0), "#2e7d54")
        self.assertEqual(tile_color(-5.0), "#b44434")
        self.assertEqual(tile_color(0.5), "#8a7f6a")


class PortfolioTests(unittest.TestCase):
    def test_valuation_and_divine_total(self):
        from poe2_market_ml.data.storage import StashEntry

        entries = [StashEntry("chaos", "Chaos Orb", 10, 0), StashEntry("divine", "Divine Orb", 2, 0)]
        by_id = {"chaos": _item("chaos", "Chaos Orb", "Currency", 14.0),
                 "divine": _item("divine", "Divine Orb", "Currency", 300.0)}
        pf = value_portfolio(entries, by_id, 300.0)
        self.assertAlmostEqual(pf.total_ex, 740.0)
        self.assertAlmostEqual(pf.total_divine, 740.0 / 300.0)
        self.assertEqual(pf.rows[0].entry.item_id, "divine")
        self.assertAlmostEqual(pf.rows[0].share_pct, 600.0 / 740.0 * 100)

    def test_unpriced_entries_count_as_zero(self):
        from poe2_market_ml.data.storage import StashEntry

        entries = [StashEntry("nope", "Unknown Thing", 5, 0)]
        pf = value_portfolio(entries, {}, 300.0)
        self.assertEqual(pf.total_ex, 0.0)
        self.assertEqual(pf.unpriced, ["Unknown Thing"])

    def test_portfolio_history_recorded_once_per_day(self):
        db = _db()
        db.record_portfolio_history("Conquerors of Wraeclast", 100.0, 0.33)
        db.record_portfolio_history("Conquerors of Wraeclast", 120.0, 0.4)
        hist = db.get_portfolio_history("Conquerors of Wraeclast")
        self.assertEqual(len(hist), 1)
        self.assertAlmostEqual(hist[0][1], 100.0)

    def test_schema_v4_has_portfolio_table_and_watch_kind(self):
        db = _db()
        with db._connect() as conn:
            tables = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            self.assertIn("portfolio_history", tables)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(watchlist)").fetchall()}
            self.assertIn("kind", cols)
            self.assertIn("pct", cols)
            version = conn.execute("PRAGMA user_version").fetchone()[0]
        self.assertEqual(version, 4)


class AlertRuleTests(unittest.TestCase):
    def test_change_rule_fires_on_24h_move(self):
        db = _db()
        it = _item("chaos", "Chaos Orb", "Currency", 14.0, spark=[0.0, 1.0, 12.0])
        db.add_watch("Conquerors of Wraeclast", "chaos", "Chaos Orb", "above", 0.0,
                     kind="change", pct=10.0)
        alerts = check_watchlist(db, "Conquerors of Wraeclast", {"chaos": it})
        self.assertEqual(len(alerts), 1)
        self.assertIn("12.0%", alerts[0].message)
        hist = db.get_alert_history("Conquerors of Wraeclast")
        self.assertEqual(hist[0].kind, "change")
        self.assertEqual(hist[0].pct, 10.0)

    def test_change_rule_does_not_fire_below_threshold(self):
        db = _db()
        it = _item("chaos", "Chaos Orb", "Currency", 14.0, spark=[0.0, 1.0, 5.0])
        db.add_watch("Conquerors of Wraeclast", "chaos", "Chaos Orb", "above", 0.0,
                     kind="change", pct=10.0)
        self.assertEqual(check_watchlist(db, "Conquerors of Wraeclast", {"chaos": it}), [])

    def test_change_rule_needs_sparkline(self):
        db = _db()
        it = _item("chaos", "Chaos Orb", "Currency", 14.0, spark=[])
        db.add_watch("Conquerors of Wraeclast", "chaos", "Chaos Orb", "above", 0.0,
                     kind="change", pct=10.0)
        self.assertEqual(check_watchlist(db, "Conquerors of Wraeclast", {"chaos": it}), [])

    def test_price_rule_still_works(self):
        db = _db()
        it = _item("chaos", "Chaos Orb", "Currency", 14.0)
        db.add_watch("Conquerors of Wraeclast", "chaos", "Chaos Orb", "above", 10.0)
        self.assertEqual(len(check_watchlist(db, "Conquerors of Wraeclast", {"chaos": it})), 1)


class ScoutTests(unittest.TestCase):
    # Canned response in the shape verified live 2026-12-20.
    LEAGUES = [{"Value": "Conquerors of Wraeclast", "ShortName": "conquerors",
                "IsCurrent": True, "DivinePrice": 317.5}]
    PAGE = {"CurrentPage": 1, "Pages": 1, "Total": 2, "Items": [
        {"ApiId": "chaos", "Text": "Chaos Orb", "CurrentPrice": 13.3, "CurrentQuantity": 100},
        {"ApiId": "exalted", "Text": "Exalted Orb", "CurrentPrice": 1.0, "CurrentQuantity": 50},
    ]}

    def test_parse_leagues(self):
        self.assertEqual(parse_leagues(self.LEAGUES),
                         {"Conquerors of Wraeclast": "conquerors"})
        self.assertEqual(parse_leagues("not a list"), {})

    def test_parse_currency_page(self):
        prices, pages = parse_currency_page(self.PAGE)
        self.assertEqual(prices, {"Chaos Orb": 13.3, "Exalted Orb": 1.0})
        self.assertEqual(pages, 1)
        self.assertEqual(parse_currency_page({"Items": "nope"}), ({}, 0))
        self.assertEqual(parse_currency_page(None), ({}, 0))

    def _transport(self, status=200):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/Leagues"):
                return httpx.Response(200, json=self.LEAGUES)
            return httpx.Response(status, json=self.PAGE)
        return httpx.MockTransport(handler)

    def test_fetch_currency_with_mock_transport(self):
        db = _db()
        client = Poe2ScoutClient(db, transport=self._transport(), sleep=lambda s: None)
        prices = client.fetch_currency("Conquerors of Wraeclast")
        self.assertEqual(prices, {"Chaos Orb": 13.3, "Exalted Orb": 1.0})

    def test_fetch_currency_uses_cache_second_time(self):
        db = _db()
        client = Poe2ScoutClient(db, transport=self._transport(), sleep=lambda s: None)
        client.fetch_currency("Conquerors of Wraeclast")
        calls = {"n": 0}

        def counting(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            raise httpx.ConnectError("must not be called", request=request)

        client2 = Poe2ScoutClient(db, transport=httpx.MockTransport(counting), sleep=lambda s: None)
        self.assertEqual(client2.fetch_currency("Conquerors of Wraeclast"),
                         {"Chaos Orb": 13.3, "Exalted Orb": 1.0})
        self.assertEqual(calls["n"], 0)

    def test_fetch_currency_failure_returns_empty(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, json={})

        db = _db()
        client = Poe2ScoutClient(db, transport=httpx.MockTransport(handler), sleep=lambda s: None)
        self.assertEqual(client.fetch_currency("Conquerors of Wraeclast"), {})

    def test_unknown_league_returns_empty(self):
        db = _db()
        client = Poe2ScoutClient(db, transport=self._transport(), sleep=lambda s: None)
        self.assertEqual(client.fetch_currency("Made Up League"), {})


class ThemeTests(unittest.TestCase):
    def test_parchment_palette(self):
        from poe2_market_ml.ui.theme import BG, CARD, GOLD, GREEN, RED, TEXT

        self.assertEqual(BG, "#f3efe6")
        self.assertEqual(CARD, "#fffdf7")
        self.assertEqual(GOLD, "#c9a227")
        self.assertEqual(GREEN, "#2e7d54")
        self.assertEqual(RED, "#b44434")
        self.assertEqual(TEXT, "#221c12")

    def test_section_labels_are_uppercase(self):
        from PySide6.QtWidgets import QApplication

        QApplication.instance() or QApplication([])
        from poe2_market_ml.ui.tabs import section

        self.assertEqual(section("Movers").text(), "MOVERS")


if __name__ == "__main__":
    unittest.main()
