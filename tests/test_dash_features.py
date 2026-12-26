"""Tests for the 0.6.0 work: chart indicators, market map, portfolio,
24h-change alerts, poe2scout cross-check, and the dark theme."""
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
    build_daily_closes,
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
    def test_daily_closes_from_snapshots(self):
        # Three points on one day, two on the next: the close is the
        # last point of each day.
        day1 = int(datetime.datetime(2026, 12, 18, 10, tzinfo=datetime.timezone.utc).timestamp())
        day2 = int(datetime.datetime(2026, 12, 19, 10, tzinfo=datetime.timezone.utc).timestamp())
        hist = [(day1, 10.0), (day1 + 3600, 12.0), (day1 + 7200, 11.0),
                (day2, 11.0), (day2 + 3600, 9.0)]
        closes = build_daily_closes(hist)
        self.assertEqual(len(closes), 2)
        self.assertEqual(closes[0], ("2026-12-18", 11.0))
        self.assertEqual(closes[1], ("2026-12-19", 9.0))

    def test_daily_close_backfill_day_uses_its_own_close(self):
        day1 = int(datetime.datetime(2026, 12, 18, 10, tzinfo=datetime.timezone.utc).timestamp())
        closes = build_daily_closes([(day1, 10.0)], {"2026-12-19": 12.0})
        self.assertEqual(closes[1], ("2026-12-19", 12.0))

    def test_daily_close_live_day_wins_over_backfill(self):
        day1 = int(datetime.datetime(2026, 12, 18, 10, tzinfo=datetime.timezone.utc).timestamp())
        closes = build_daily_closes([(day1, 10.0), (day1 + 3600, 11.0)], {"2026-12-18": 99.0})
        self.assertEqual(closes[0][1], 11.0)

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

    def test_tiles_skip_zero_volume(self):
        items = [_item("a", "A", "Currency", 1, vol=0), _item("b", "B", "Currency", 1, vol=3)]
        self.assertEqual([t.item.item_id for t in treemap_tiles(items, "Currency")], ["b"])

    def test_tile_color_scale(self):
        # Capped scale: deep red at -15%, grey-brown at 0%, bright
        # green at +15%; anything beyond the cap stays at the cap.
        self.assertEqual(tile_color(15.0), "#1f9d55")
        self.assertEqual(tile_color(300.0), "#1f9d55")
        self.assertEqual(tile_color(-15.0), "#8f2d2d")
        self.assertEqual(tile_color(-90.0), "#8f2d2d")
        self.assertEqual(tile_color(0.0), "#6f665b")
        # No change data is dark grey, grouped smaller items their own grey.
        self.assertEqual(tile_color(None), "#3a3835")
        self.assertEqual(tile_color(None, grouped=True), "#4a443c")

    def test_treemap_tiles_fill_area_without_overlap(self):
        from poe2_market_ml.domain.marketmap import layout_treemap

        items = [_item(f"i{i}", f"Item {i}", "Currency", 1, vol=v)
                 for i, v in enumerate([200000, 150000, 90000, 40000, 20000, 8000, 3000, 900, 300, 50])]
        tiles = treemap_tiles(items, "Currency")
        layout_treemap(tiles, 1200, 500)
        rects = [t.rect for t in tiles]
        self.assertAlmostEqual(sum(w * h for _, _, w, h in rects), 1200 * 500, delta=1.0)
        for i, a in enumerate(rects):
            for b in rects[i + 1:]:
                ox = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
                oy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
                self.assertFalse(ox > 0.01 and oy > 0.01, f"tiles overlap: {a} {b}")

    def test_treemap_area_is_log_scaled_not_linear(self):
        # Chaos trades ~200,000 Divine/day, most items under 100.
        # Linear sizing gave the big item almost the whole map; log
        # sizing must keep it under half and leave the small item a
        # visible tile.
        import math

        from poe2_market_ml.domain.marketmap import layout_treemap

        items = [_item("big", "Big", "Currency", 1, vol=200_000),
                 _item("mid", "Mid", "Currency", 1, vol=10_000),
                 _item("small", "Small", "Currency", 1, vol=100)]
        tiles = treemap_tiles(items, "Currency")
        layout_treemap(tiles, 1200, 500)
        areas = [t.rect[2] * t.rect[3] for t in tiles]
        total = 1200 * 500
        self.assertLess(areas[0] / total, 0.5)
        self.assertGreater(areas[2] / total, 0.05)
        self.assertAlmostEqual(areas[0] / areas[2],
                               math.log1p(200_000) / math.log1p(100), delta=0.05)

    def test_small_items_grouped_into_other_tile(self):
        from poe2_market_ml.domain.marketmap import MAP_TILE_LIMIT, layout_treemap

        vols = [200_000, 190_000, 30_000, 26_000, 13_000, 9_000, 7_000,
                6_500, 6_000, 4_500, 3_900, 3_300, 1_200, 1_100, 1_000,
                900, 800, 700, 600, 500, 450, 400, 350, 300,
                100, 90, 80, 70, 60, 50, 40, 30, 20]
        assert len(vols) == MAP_TILE_LIMIT + 9
        items = [_item(f"i{i}", f"Item {i}", "Currency", 1, vol=v)
                 for i, v in enumerate(vols)]
        tiles = treemap_tiles(items, "Currency")
        self.assertEqual(len(tiles), MAP_TILE_LIMIT + 1)
        group = tiles[-1]
        self.assertTrue(group.is_group)
        self.assertEqual(group.grouped_count, 9)
        self.assertIsNone(group.item)
        layout_treemap(tiles, 1200, 500)
        # No slivers: every tile, grouped one included, is big enough
        # to hold text at map size.
        for t in tiles:
            self.assertGreater(t.rect[2], 40, t.name)
            self.assertGreater(t.rect[3], 30, t.name)

    def test_no_sparkline_history_means_no_change_data(self):
        short = _item("a", "A", "Currency", 1, vol=50, change=42.0, spark=[0.0, 1.0])
        full = _item("b", "B", "Currency", 1, vol=60, change=42.0,
                     spark=[0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 42.0])
        tiles = {t.item.item_id: t for t in treemap_tiles([short, full], "Currency")}
        self.assertIsNone(tiles["a"].change_7d)
        self.assertEqual(tiles["b"].change_7d, 42.0)

    def test_exalted_orb_tile_shows_zero_change(self):
        items = [_item("exalted", "Exalted Orb", "Currency", 1, vol=100, change=-66.25)]
        self.assertEqual(treemap_tiles(items, "Currency")[0].change_7d, 0.0)


class MoversTests(unittest.TestCase):
    def test_change_24h_is_last_day_not_last_point(self):
        from poe2_market_ml.domain.indicators import change_24h

        # Cumulative points: the 24h move is (1.12 / 1.01 - 1).
        self.assertAlmostEqual(change_24h([0.0, 1.0, 12.0]), 10.89, delta=0.01)
        self.assertIsNone(change_24h([]))
        self.assertIsNone(change_24h([5.0]))

    def test_exalted_orb_change_is_zero(self):
        from poe2_market_ml.domain.indicators import display_change_7d

        self.assertEqual(display_change_7d("Exalted Orb", -66.25), 0.0)
        self.assertEqual(display_change_7d("Chaos Orb", -4.99), -4.99)

    def test_thin_items_are_hidden_not_shown(self):
        from poe2_market_ml.domain.indicators import liquid_movers

        thin = _item("thin", "Thin Unique", "Uniques", 400, vol=5, change=3020.0,
                     spark=[100.0, 500.0, 1000.0, 1500.0, 2000.0, 2500.0, 3020.0])
        liquid = _item("chaos", "Chaos Orb", "Currency", 13.0, vol=198000, change=-5.0,
                       spark=[-6.0, -20.0, -32.0, -22.0, 3.0, 7.0, -5.0])
        rising, falling, hidden = liquid_movers([thin, liquid])
        names = [it.name for it in rising + falling]
        self.assertNotIn("Thin Unique", names)
        self.assertEqual(hidden, 1)

    def test_fewer_than_five_shown_when_few_pass(self):
        from poe2_market_ml.domain.indicators import liquid_movers

        one = _item("chaos", "Chaos Orb", "Currency", 13.0, vol=198000, change=-5.0,
                    spark=[-6.0, -20.0, -32.0, -22.0, 3.0, 7.0, -5.0])
        rising, falling, hidden = liquid_movers([one])
        self.assertEqual(len(rising), 1)
        self.assertEqual(len(falling), 1)
        self.assertEqual(hidden, 0)

    def test_no_liquid_movers_is_empty_not_junk(self):
        from poe2_market_ml.domain.indicators import liquid_movers

        thin = _item("thin", "Thin Unique", "Uniques", 400, vol=5, change=3020.0,
                     spark=[100.0, 500.0, 1000.0, 1500.0, 2000.0, 2500.0, 3020.0])
        rising, falling, hidden = liquid_movers([thin])
        self.assertEqual(rising, [])
        self.assertEqual(falling, [])
        self.assertEqual(hidden, 1)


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
        # Sparkline points are cumulative % against 7 days ago, so the
        # 24h move here is (1.12 / 1.01 - 1) = +10.9%, not the last
        # point's +12.0% (that is the 7-day move).
        db = _db()
        it = _item("chaos", "Chaos Orb", "Currency", 14.0, spark=[0.0, 1.0, 12.0])
        db.add_watch("Conquerors of Wraeclast", "chaos", "Chaos Orb", "above", 0.0,
                     kind="change", pct=10.0)
        alerts = check_watchlist(db, "Conquerors of Wraeclast", {"chaos": it})
        self.assertEqual(len(alerts), 1)
        self.assertIn("10.9%", alerts[0].message)
        hist = db.get_alert_history("Conquerors of Wraeclast")
        self.assertEqual(hist[0].kind, "change")
        self.assertEqual(hist[0].pct, 10.0)

    def test_change_rule_uses_24h_move_not_7d_total(self):
        # Last point +12.0% is the 7-day move; the 24h move is only
        # +3.96% (1.05 / 1.01 - 1), so a 10% rule must not fire.
        db = _db()
        it = _item("chaos", "Chaos Orb", "Currency", 14.0, spark=[0.0, 1.0, 5.0])
        db.add_watch("Conquerors of Wraeclast", "chaos", "Chaos Orb", "above", 0.0,
                     kind="change", pct=10.0)
        self.assertEqual(check_watchlist(db, "Conquerors of Wraeclast", {"chaos": it}), [])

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
    def test_dark_palette(self):
        # 0.8.0: palette is the Ryuvaak Gear Plan tokens.
        from poe2_market_ml.ui.theme import BG, CARD, GOLD, GREEN, RED, TEXT

        self.assertEqual(BG, "#0c0906")
        self.assertEqual(CARD, "#17110b")
        self.assertEqual(GOLD, "#c9a45c")
        self.assertEqual(GREEN, "#8fbf6f")
        self.assertEqual(RED, "#e07a52")
        self.assertEqual(TEXT, "#ede1c9")

    def test_text_reads_on_dark_cards(self):
        # WCAG contrast of TEXT on CARD must clear 4.5:1.
        from poe2_market_ml.ui.theme import BG, CARD, MUTED, TEXT

        def lum(hexs: str) -> float:
            rgb = [int(hexs[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            rgb = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
            return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]

        def ratio(a: str, b: str) -> float:
            la, lb = sorted((lum(a), lum(b)), reverse=True)
            return (la + 0.05) / (lb + 0.05)

        self.assertGreater(ratio(TEXT, CARD), 4.5)
        self.assertGreater(ratio(MUTED, CARD), 4.5)
        self.assertGreater(ratio(TEXT, BG), 4.5)

    def test_section_labels_are_uppercase(self):
        from PySide6.QtWidgets import QApplication

        QApplication.instance() or QApplication([])
        from poe2_market_ml.ui.tabs import section

        self.assertEqual(section("Movers").text(), "MOVERS")


if __name__ == "__main__":
    unittest.main()
