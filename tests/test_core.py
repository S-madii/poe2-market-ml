import sys
import unittest
from pathlib import Path
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from poe2_market_ml.domain.act_mapper import evaluate_for_stage
from poe2_market_ml.domain.buy_advisor import find_buy_opportunities, summarize_shopping_list
from poe2_market_ml.platform.clipboard_watch import match_market_item, parse_item_text
from poe2_market_ml.data.fetcher import MarketItem
from poe2_market_ml.domain.ml_engine import PriceForecaster, rank_for_stage
from poe2_market_ml.domain.planner import check_watchlist, find_flips, plan_sales
from poe2_market_ml.data.storage import MarketDatabase, StashEntry


def _item(iid: str, name: str, cat: str, ex: float, vol: float = 10.0) -> MarketItem:
    return MarketItem(
        item_id=iid,
        name=name,
        category=cat,
        primary_value_divine=ex / 250.0,
        exalt_value=ex,
        chaos_value=ex / 12.0,
        volume_divine=vol,
        max_volume_currency="exalted",
        max_volume_rate=ex,
        total_change_7d=5.0,
        sparkline=[0.0, 1.0, 2.0, 1.5, 3.0, 4.0, 5.0],
    )


class CoreTests(unittest.TestCase):
    def test_clipboard_parser_and_match(self) -> None:
        gem = parse_item_text(
            "Item Class: Uncut Support Gems\nRarity: Currency\nUncut Support Gem\n--------\nLevel: 3\n"
        )
        self.assertIsNotNone(gem)
        self.assertEqual(gem.gem_level, 3)

        items = [_item("uncut-support-gem-3", "Uncut Support Gem (Level 3)", "UncutGems", 5.8)]
        matched = match_market_item(gem, items)
        self.assertIsNotNone(matched)
        self.assertEqual(matched.item_id, "uncut-support-gem-3")

    def test_sell_planner_respects_keep_qty(self) -> None:
        items = {
            "chaos": _item("chaos", "Chaos Orb", "Currency", 12.0, vol=500.0),
            "uncut-support-gem-3": _item("uncut-support-gem-3", "Uncut Support Gem (Level 3)", "UncutGems", 6.0, vol=20.0),
        }
        stash = [
            StashEntry("chaos", "Chaos Orb", qty=3, keep_qty=1),
            StashEntry("uncut-support-gem-3", "Uncut Support Gem (Level 3)", qty=4, keep_qty=4),
        ]
        plan = plan_sales(stash, items, PriceForecaster(), goal_ex=30.0)
        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].item.item_id, "chaos")
        self.assertEqual(plan.steps[0].qty, 2)
        self.assertAlmostEqual(plan.protected_ex, 12.0 + 24.0)

    def test_watchlist_cooldown(self) -> None:
        db = MarketDatabase(Path(tempfile.mkdtemp()) / "t.db")
        db.add_watch("Standard", "chaos", "Chaos Orb", "above", 10.0)
        by_id = {"chaos": _item("chaos", "Chaos Orb", "Currency", 12.0)}
        first = check_watchlist(db, "Standard", by_id)
        second = check_watchlist(db, "Standard", by_id)
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 0)

    def test_stage_ranking_and_flips(self) -> None:
        items = [
            _item("chance-shard", "Chance Shard", "Currency", 1.0, vol=5.0),
            _item("chance", "Orb of Chance", "Currency", 12.0, vol=50.0),
        ]
        flips = find_flips(items)
        self.assertTrue(any(f.output == "1× Orb of Chance" for f in flips))
        self.assertTrue(all(f.est_gold_fee > 0 for f in flips))
        prof = evaluate_for_stage(items[1], "Act 4 (Lv 46–54)", 53)
        self.assertGreater(prof.farm_weight, 0.0)
        recs = rank_for_stage(items, PriceForecaster(), "Act 4 (Lv 46–54)", 53, "Exalted Orb", 50.0, {"exalts_per_chaos": 12.0})
        self.assertGreaterEqual(len(recs), 1)

    def test_buy_dip_and_shopping_list(self) -> None:
        dip_item = _item("dip", "Greater Iron Rune", "Runes", 8.0, vol=100.0)
        dip_item.sparkline = [0.0, -5.0, -10.0, -15.0, -20.0, -25.0, -30.0]
        high_item = _item("high", "Chaos Orb", "Currency", 14.0, vol=500.0)
        high_item.sparkline = [0.0, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0]

        opps = find_buy_opportunities([dip_item, high_item], PriceForecaster(), min_liquidity=10.0)
        self.assertEqual(opps[0].item.item_id, "dip")
        self.assertIn(opps[0].verdict, ("STRONG DIP", "DIP"))

        db = MarketDatabase(Path(tempfile.mkdtemp()) / "shop.db")
        db.upsert_shopping("Standard", "dip", "Greater Iron Rune", 2)
        db.upsert_shopping("Standard", "high", "Chaos Orb", 1)
        summary, rows = summarize_shopping_list(
            db.get_shopping_list("Standard"),
            {"dip": dip_item, "high": high_item},
            PriceForecaster(),
        )
        self.assertEqual(len(rows), 2)
        self.assertAlmostEqual(summary.total_ex, 30.0)
        self.assertEqual(summary.dip_count, 1)


if __name__ == "__main__":
    unittest.main()
