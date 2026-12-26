"""Tests for the 0.5.3 price-check, Currency Exchange, map and XP work."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from poe2_market_ml.data.fetcher import MarketItem
from poe2_market_ml.domain.pricecheck import (
    check_price,
    exchange_ratios,
    extract_modifiers,
    search_maps,
)
from poe2_market_ml.domain.xp_tracker import XpEntry, validate_entry, xp_summary
from poe2_market_ml.platform.clipboard_watch import parse_item_text


def _item(iid, name, cat, ex, vol=10.0):
    return MarketItem(iid, name, cat, ex / 250.0, ex, ex / 12.0, vol,
                      "exalted", ex, 0.0, [0.0, 1.0, 2.0])


CHAOS_TEXT = (
    "Item Class: Currency\nRarity: Currency\nChaos Orb\n--------\n"
    "Stack Size: 3/20\n--------\nReroll a Rare item, keeping all modifiers except\n"
    "for implicit modifiers.\n--------\nRight click this item then left click a Rare item to apply it.\n"
)

GEM_TEXT = (
    "Item Class: Uncut Support Gems\nRarity: Currency\nUncut Support Gem\n--------\nLevel: 3\n"
)

GEAR_TEXT = (
    "Item Class: Body Armour\nRarity: Rare\nDoom Carapace\nSaint's Hauberk\n--------\n"
    "Armour: 120\n--------\n+50 to maximum Life\n+20% to Fire Resistance\n--------\n"
    "Item Level: 55\n"
)

WAYSTONE_TEXT = (
    "Item Class: Waystones\nRarity: Normal\nWaystone (Tier 5)\n--------\n"
    "Item Level: 60\n"
)


class PriceCheckTests(unittest.TestCase):
    def test_paste_chaos_orb_exact(self):
        parsed = parse_item_text(CHAOS_TEXT)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.stack_size, 3)
        items = [_item("chaos", "Chaos Orb", "Currency", 13.0, vol=500.0)]
        res = check_price(parsed, items)
        self.assertEqual(res.confidence, "exact")
        self.assertIsNotNone(res.item)
        self.assertEqual(res.item.item_id, "chaos")

    def test_paste_uncut_gem_uses_level(self):
        parsed = parse_item_text(GEM_TEXT)
        items = [_item("uncut-support-gem-3", "Uncut Support Gem (Level 3)", "UncutGems", 5.8)]
        res = check_price(parsed, items)
        self.assertEqual(res.confidence, "exact")
        self.assertEqual(res.item.item_id, "uncut-support-gem-3")

    def test_gear_says_no_exchange_price(self):
        parsed = parse_item_text(GEAR_TEXT)
        items = [_item("chaos", "Chaos Orb", "Currency", 13.0)]
        res = check_price(parsed, items)
        self.assertIsNone(res.item)
        self.assertEqual(res.confidence, "none")
        self.assertIn("Gear has no Currency Exchange price", res.confidence_note)
        # Modifiers are shown, not valued.
        self.assertIn("+50 to maximum Life", res.modifiers)
        self.assertNotIn("Item Level: 55", res.modifiers)

    def test_unique_falls_back_to_scout_price(self):
        # 0.9.0: uniques never trade on the exchange, so a pasted unique
        # gets its poe2scout cross-check price — labelled as such, never
        # as an exchange price. Polcirkeln at 0.0633 Chaos is 0.0044 Ex
        # at 1 Chaos = 0.069 Ex.
        unique_text = (
            "Item Class: Rings\nRarity: Unique\nPolcirkeln\nSapphire Ring\n--------\n"
            "Ring Level: 1\n--------\n+30% to Cold Resistance\n--------\nItem Level: 55\n"
        )
        parsed = parse_item_text(unique_text)
        self.assertIsNotNone(parsed)
        items = [_item("chaos", "Chaos Orb", "Currency", 13.0)]
        res = check_price(parsed, items, {"Polcirkeln": 0.0044})
        self.assertIsNone(res.item)
        self.assertEqual(res.confidence, "none")
        self.assertAlmostEqual(res.scout_price_ex, 0.0044)
        self.assertIn("poe2scout", res.confidence_note)

    def test_unique_without_scout_price_stays_unpriced(self):
        unique_text = (
            "Item Class: Rings\nRarity: Unique\nPolcirkeln\nSapphire Ring\n--------\n"
            "Item Level: 55\n"
        )
        parsed = parse_item_text(unique_text)
        res = check_price(parsed, [_item("chaos", "Chaos Orb", "Currency", 13.0)])
        self.assertIsNone(res.item)
        self.assertIsNone(res.scout_price_ex)
        self.assertIn("Gear has no Currency Exchange price", res.confidence_note)

    def test_rare_does_not_use_scout_price(self):
        parsed = parse_item_text(GEAR_TEXT)
        res = check_price(parsed, [_item("chaos", "Chaos Orb", "Currency", 13.0)],
                          {"Doom Carapace": 5.0})
        self.assertIsNone(res.scout_price_ex)

    def test_fuzzy_match_says_so(self):
        parsed = parse_item_text(CHAOS_TEXT.replace("Chaos Orb", "Chao Orb"))
        items = [_item("chaos", "Chaos Orb", "Currency", 13.0)]
        res = check_price(parsed, items)
        self.assertEqual(res.confidence, "fuzzy")
        self.assertIn("Close match only", res.confidence_note)

    def test_not_item_text(self):
        self.assertIsNone(parse_item_text("hello world"))
        res = check_price(None, [])
        self.assertEqual(res.confidence, "none")

    def test_modifiers_drop_metadata(self):
        mods = extract_modifiers(GEAR_TEXT)
        self.assertIn("+20% to Fire Resistance", mods)
        self.assertNotIn("Armour: 120", mods)
        self.assertNotIn("Item Level: 55", mods)


class ExchangeTests(unittest.TestCase):
    def test_ratios_ranked_by_volume(self):
        items = [
            _item("chaos", "Chaos Orb", "Currency", 13.0, vol=500.0),
            _item("divine", "Divine Orb", "Currency", 300.0, vol=900.0),
            _item("exalted", "Exalted Orb", "Currency", 1.0, vol=800.0),
            _item("rune", "Desert Rune", "Runes", 3.0, vol=999.0),
        ]
        rates = {"exalts_per_divine": 300.0, "chaos_per_divine": 3600.0, "exalts_per_chaos": 12.0}
        anchors, rows = exchange_ratios(items, rates)
        self.assertEqual(anchors["exalts_per_divine"], 300.0)
        # Only Currency items, ranked by volume: Divine, Exalted, Chaos.
        self.assertEqual([r.name for r in rows], ["Divine Orb", "Exalted Orb", "Chaos Orb"])
        self.assertAlmostEqual(rows[0].divine_each, 1.2)
        self.assertAlmostEqual(rows[2].chaos_each, 13.0 / 12.0)

    def test_ratios_empty_without_rates(self):
        anchors, rows = exchange_ratios([], {})
        self.assertEqual(rows, [])
        self.assertEqual(anchors["exalts_per_divine"], 0.0)


class MapSearchTests(unittest.TestCase):
    def test_fragments_are_searchable(self):
        items = [
            _item("simulacrum", "Simulacrum", "Fragments", 50.0),
            _item("chaos", "Chaos Orb", "Currency", 13.0),
        ]
        self.assertEqual([i.name for i in search_maps(items, "simul")], ["Simulacrum"])
        self.assertEqual(search_maps(items, "waystone"), [])

    def test_waystone_has_no_exchange_price(self):
        parsed = parse_item_text(WAYSTONE_TEXT)
        items = [_item("simulacrum", "Simulacrum", "Fragments", 50.0)]
        res = check_price(parsed, items)
        self.assertIsNone(res.item)
        self.assertTrue(res.is_map)
        self.assertIn("not traded on the Currency Exchange", res.confidence_note)


class XpTrackerTests(unittest.TestCase):
    def test_gain_and_rate(self):
        entries = [XpEntry(55, 10.0, 1000.0), XpEntry(56, 40.0, 1000.0 + 3600.0)]
        s = xp_summary(entries)
        self.assertIsNotNone(s)
        self.assertAlmostEqual(s.levels_gained, 1.3)
        self.assertAlmostEqual(s.levels_per_hour, 1.3)

    def test_needs_two_entries(self):
        self.assertIsNone(xp_summary([XpEntry(55, 10.0, 1000.0)]))
        self.assertIsNone(xp_summary([]))

    def test_backwards_xp_reports_nothing(self):
        entries = [XpEntry(56, 40.0, 1000.0), XpEntry(55, 10.0, 4600.0)]
        self.assertIsNone(xp_summary(entries))

    def test_validation(self):
        self.assertIsNone(validate_entry(55, 0.0))
        self.assertIsNotNone(validate_entry(0, 50.0))
        self.assertIsNotNone(validate_entry(55, 100.0))


if __name__ == "__main__":
    unittest.main()
