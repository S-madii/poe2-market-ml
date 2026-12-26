"""0.9.0: currency conversion chains.

The chain finder prices multi-hop loops. Two facts the tests pin
down, because getting either wrong would cost the user real currency:

1. A loop priced at live mid-prices can never show a profit — every
   item has one mid price, so the rates around any cycle telescope to
   exactly zero gross margin, and the gold fees make it lose. The
   user's Chaos -> Exalted -> Regal -> Chaos loop must show as losing
   at live-style mids.
2. The same loop priced at the rates the user read in the exchange
   window (16 Ex per Chaos, 1.9 Regal per Ex, 18 Regal per Chaos)
   really does pay on paper — and it stops paying the moment the
   Regal -> Chaos leg is priced at the real buy-now rate with the
   Regal at its live ~1 Ex value.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from poe2_market_ml.data.fetcher import MarketItem
from poe2_market_ml.domain.chains import (
    evaluate_loop,
    evaluate_named_loop,
    evaluate_user_loop,
    find_chains,
    live_rate,
)


def _item(iid: str, name: str, ex: float, vol: float) -> MarketItem:
    return MarketItem(
        item_id=iid,
        name=name,
        category="Currency",
        primary_value_divine=ex / 250.0,
        exalt_value=ex,
        chaos_value=ex / 14.5,
        volume_divine=vol,
        max_volume_currency="divine",
        max_volume_rate=250.0 / ex,
        total_change_7d=0.0,
        sparkline=[0.0] * 7,
    )


def _live_items() -> list[MarketItem]:
    """Live-style rates, 2026-12-26: 1 Chaos ~14.5 Ex, 1 Regal ~1 Ex,
    1 Divine ~354 Ex, with real daily volumes (Divine/day)."""
    return [
        _item("chaos", "Chaos Orb", 14.5, 397669.0),
        _item("exalted", "Exalted Orb", 1.0, 17134.0),
        _item("regal", "Regal Orb", 1.0, 141.7),
        _item("divine", "Divine Orb", 354.0, 397669.0),
        _item("alchemy", "Orb of Alchemy", 0.25, 566.7),
        _item("chance", "Orb of Chance", 0.9, 800.0),
    ]


class ChainEngineTests(unittest.TestCase):
    def test_user_loop_at_live_mids_loses(self):
        chain = evaluate_named_loop(
            _live_items(), ["Chaos Orb", "Exalted Orb", "Regal Orb", "Chaos Orb"], 1.0)
        self.assertIsNotNone(chain)
        self.assertFalse(chain.profitable)
        self.assertAlmostEqual(chain.gross_pct, 0.0, places=6)
        self.assertAlmostEqual(chain.end_amount, 1.0, places=6)
        self.assertGreater(chain.est_gold_fee, 0)
        self.assertIn("Loses money", chain.verdict)
        self.assertEqual(chain.basis, "live mid-prices")

    def test_user_loop_at_in_game_rates_pays(self):
        # Rates as the user read them: 16 Ex per Chaos, 1.9 Regal per
        # Ex, 1/18 Chaos per Regal. 1 -> 16 -> 30.4 -> 1.69 Chaos.
        by_id = {it.item_id: it for it in _live_items()}
        chain = evaluate_user_loop(by_id, "chaos", ["exalted", "regal", "chaos"],
                                   [16.0, 1.9, 1.0 / 18.0], 1.0)
        self.assertIsNotNone(chain)
        self.assertTrue(chain.profitable)
        self.assertAlmostEqual(chain.end_amount, 30.4 / 18.0, places=6)
        self.assertGreater(chain.gross_pct, 60.0)
        self.assertEqual(chain.basis, "your rates")

    def test_user_loop_with_real_regal_value_loses(self):
        # Same loop, but the Regal priced at its live value (~1 Ex,
        # so 1 Ex buys 1 Regal, not 1.9) and Chaos bought at the real
        # buy-now rate of 18 Regal: 1 -> 16 -> 16 -> 0.89 Chaos.
        by_id = {it.item_id: it for it in _live_items()}
        chain = evaluate_user_loop(by_id, "chaos", ["exalted", "regal", "chaos"],
                                   [16.0, 1.0, 1.0 / 18.0], 1.0)
        self.assertIsNotNone(chain)
        self.assertFalse(chain.profitable)
        self.assertAlmostEqual(chain.end_amount, 16.0 / 18.0, places=6)
        self.assertLess(chain.gross_pct, 0.0)

    def test_synthetic_profitable_loop_found(self):
        # One leg 30% better than the mid: the loop must pay after fees.
        by_id = {it.item_id: it for it in _live_items()}
        legs = [
            ("chaos", "exalted", 16.0),          # mid would be 14.5
            ("exalted", "regal", 1.0),
            ("regal", "chaos", 1.0 / 14.4),
        ]
        chain = evaluate_loop(legs, 1.0, by_id, "live mid-prices")
        self.assertIsNotNone(chain)
        self.assertTrue(chain.profitable)
        self.assertAlmostEqual(chain.end_amount, 16.0 / 14.4, places=6)

    def test_two_hop_round_trip_loses_on_fees(self):
        by_id = {it.item_id: it for it in _live_items()}
        chain = evaluate_loop(
            [("chaos", "exalted", live_rate(by_id["chaos"], by_id["exalted"])),
             ("exalted", "chaos", live_rate(by_id["exalted"], by_id["chaos"]))],
            1.0, by_id, "live mid-prices")
        self.assertIsNotNone(chain)
        self.assertFalse(chain.profitable)
        self.assertAlmostEqual(chain.gross_pct, 0.0, places=6)
        self.assertGreater(chain.est_gold_fee, 0)

    def test_find_chains_at_mids_never_profitable(self):
        chains = find_chains(_live_items(), start_amount=1.0)
        self.assertTrue(chains)
        for chain in chains:
            self.assertFalse(chain.profitable)
            self.assertAlmostEqual(chain.gross_pct, 0.0, places=6)
        # Most liquid loops first: the top rows start at Chaos/Divine.
        self.assertIn(chains[0].start_name, ("Chaos Orb", "Divine Orb"))

    def test_limiting_leg_and_max_size(self):
        # Regal is the thinnest leg: 141.7 Divine/day against a Chaos
        # worth 0.058 Divine, so the loop caps at ~2443 Chaos.
        chain = evaluate_named_loop(
            _live_items(), ["Chaos Orb", "Exalted Orb", "Regal Orb", "Chaos Orb"], 1.0)
        self.assertIsNotNone(chain)
        self.assertEqual(chain.limiting_leg, "Exalted Orb → Regal Orb")
        self.assertAlmostEqual(chain.max_start_amount, 141.7 / (14.5 / 250.0), places=0)

    def test_invalid_loops_rejected(self):
        by_id = {it.item_id: it for it in _live_items()}
        # Unknown currency.
        self.assertIsNone(evaluate_named_loop(
            _live_items(), ["Chaos Orb", "Exalted Orb", "Nope Orb", "Chaos Orb"]))
        # Not closed.
        self.assertIsNone(evaluate_named_loop(
            _live_items(), ["Chaos Orb", "Exalted Orb", "Regal Orb", "Divine Orb"]))
        # Repeated currency.
        self.assertIsNone(evaluate_loop(
            [("chaos", "exalted", 14.5), ("exalted", "chaos", 1.0 / 14.5),
             ("chaos", "exalted", 14.5), ("exalted", "chaos", 1.0 / 14.5)],
            1.0, by_id, "live mid-prices"))
        # Zero rate.
        self.assertIsNone(evaluate_user_loop(
            by_id, "chaos", ["exalted", "regal", "chaos"], [16.0, 0.0, 1.0 / 18.0], 1.0))
        # Zero start amount.
        self.assertIsNone(evaluate_named_loop(
            _live_items(), ["Chaos Orb", "Exalted Orb", "Regal Orb", "Chaos Orb"], 0.0))

    def test_gold_fee_grows_with_hops(self):
        by_id = {it.item_id: it for it in _live_items()}
        two = evaluate_loop(
            [("chaos", "exalted", 14.5), ("exalted", "chaos", 1.0 / 14.5)],
            1.0, by_id, "live mid-prices")
        three = evaluate_named_loop(
            _live_items(), ["Chaos Orb", "Exalted Orb", "Regal Orb", "Chaos Orb"], 1.0)
        self.assertIsNotNone(two)
        self.assertIsNotNone(three)
        self.assertGreater(three.est_gold_fee, two.est_gold_fee)


if __name__ == "__main__":
    unittest.main()
