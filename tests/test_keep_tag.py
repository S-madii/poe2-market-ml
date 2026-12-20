"""0.5.2: KEEP tag — core currency / crafting staples and stash Keep."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from poe2_market_ml.data.fetcher import MarketItem
from poe2_market_ml.domain.keep import KEEP_NOTE_CORE, KEEP_NOTE_STAPLE, is_keep_worthy, keep_note, keep_reason
from poe2_market_ml.domain.ml_engine import PriceForecaster, rank_for_stage


def _item(iid: str, name: str, ex: float = 10.0, vol: float = 100.0) -> MarketItem:
    return MarketItem(
        item_id=iid, name=name, category="Currency",
        primary_value_divine=ex / 250.0, exalt_value=ex, chaos_value=ex / 12.0,
        volume_divine=vol, max_volume_currency="exalted", max_volume_rate=ex,
        total_change_7d=0.0, sparkline=[0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    )


class KeepTagTests(unittest.TestCase):
    def test_core_currency_is_tagged(self) -> None:
        for name in ("Chaos Orb", "Exalted Orb", "Divine Orb"):
            it = _item(name.lower().replace(" ", "-"), name)
            self.assertTrue(is_keep_worthy(it))
            self.assertEqual(keep_reason(it), KEEP_NOTE_CORE)
            self.assertIn("sell only the surplus", keep_note(it))

    def test_crafting_staples_are_tagged(self) -> None:
        for name in ("Blacksmith's Whetstone", "Orb of Alchemy", "Vaal Orb",
                     "Greater Jeweller's Orb", "Perfect Jeweller's Orb", "Regal Orb"):
            self.assertEqual(keep_reason(_item("x", name)), KEEP_NOTE_STAPLE)

    def test_non_core_items_are_not_tagged(self) -> None:
        for name in ("Uncut Spirit Gem (Level 14)", "Soul Core of Tacati",
                     "Scroll of Wisdom", "Essence of the Breach"):
            self.assertIsNone(keep_reason(_item("x", name)))
            self.assertFalse(is_keep_worthy(_item("x", name)))

    def test_stash_keep_tags_an_otherwise_untagged_item(self) -> None:
        gem = _item("uncut-spirit-gem-14", "Uncut Spirit Gem (Level 14)")
        self.assertIsNone(keep_reason(gem))
        self.assertEqual(keep_note(gem, stash_keep_qty=3),
                         "Kept in your stash (3) — sell only the surplus")

    def test_ranking_marks_keep_and_keeps_order(self) -> None:
        # Endgame stage, so the unlisted-currency rune ranks (campaign
        # currency not in drop_rules needs Lv 65+ to have a farm weight).
        items = [_item("chaos", "Chaos Orb", ex=13.3, vol=500.0),
                 _item("desert-rune", "Desert Rune", ex=3.2, vol=20.0),
                 _item("soul-core-tacati", "Soul Core of Tacati", ex=75.6, vol=30.0)]
        for it in items:
            it.category = "Runes" if it.item_id == "desert-rune" else ("SoulCores" if "soul-core" in it.item_id else "Currency")
        base = rank_for_stage(items, PriceForecaster(), "Endgame Maps (Lv 75+)", 80,
                              "Exalted Orb", 30.0, {"exalts_per_chaos": 12.0})
        kept = rank_for_stage(items, PriceForecaster(), "Endgame Maps (Lv 75+)", 80,
                              "Exalted Orb", 30.0, {"exalts_per_chaos": 12.0},
                              keep_by_item={"desert-rune": 2})
        # Same order, same scores, same actions — the tag is advice only.
        self.assertEqual([r.item.item_id for r in kept], [r.item.item_id for r in base])
        self.assertEqual([r.score for r in kept], [r.score for r in base])
        self.assertEqual([r.action for r in kept], [r.action for r in base])
        by_id = {r.item.item_id: r for r in kept}
        self.assertEqual(by_id["chaos"].keep_note, KEEP_NOTE_CORE)
        self.assertEqual(by_id["desert-rune"].keep_note,
                         "Kept in your stash (2) — sell only the surplus")
        self.assertEqual(by_id["soul-core-tacati"].keep_note, "")


if __name__ == "__main__":
    unittest.main()
