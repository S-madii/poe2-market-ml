"""0.9.0: currency conversion chains (loop tester).

0.9.2 removed the live chain search and table: poe.ninja gives
mid-prices only, and a loop priced at mids always closes at zero,
so the table could never show a working loop. What stays is the
tester — evaluate_loop / evaluate_user_loop — which prices a loop
at rates the user read in the exchange window. Two facts the tests
pin down, because getting either wrong would cost the user real
currency:

1. A loop priced at live mid-prices can never show a profit — every
   item has one mid price, so the rates around any cycle telescope to
   exactly zero gross margin, and the gold fees make it lose. The
   user's Chaos -> Exalted -> Regal -> Chaos loop must show as losing
   at live-style mids.
2. The same loop priced at the rates the user read in the exchange
   window can pay — 16 Ex per Chaos, 1.9 Regal per Ex, 18 Regal per
   Chaos — and the tester must say so, with the gold fee shown.
3. The tester is generic: evaluate_loop takes any legs, any length,
   with no currency names, pairs, or loops built in anywhere — the
   user's loop above is only a test case.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from poe2_market_ml.data.fetcher import MarketItem
from poe2_market_ml.domain.chains import (
    evaluate_loop,
    evaluate_user_loop,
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


def _synthetic_items() -> list[MarketItem]:
    """Four made-up currencies, no real names anywhere: the tester
    must price loops over these exactly as it does over live data."""
    return [
        _item("alpha", "Alpha Orb", 2.0, 5000.0),
        _item("beta", "Beta Orb", 0.5, 4000.0),
        _item("gamma", "Gamma Orb", 1.0, 3000.0),
        _item("delta", "Delta Orb", 0.25, 2000.0),
    ]


def _mid_legs() -> list[tuple[str, str, float]]:
    """The user's loop at live mid-prices: 14.5 Ex per Chaos, 1 Regal
    per Ex, 1/14.5 Chaos per Regal — the product is exactly 1."""
    return [
        ("chaos", "exalted", 14.5),
        ("exalted", "regal", 1.0),
        ("regal", "chaos", 1.0 / 14.5),
    ]


class ChainGenericityTests(unittest.TestCase):
    def test_user_loop_rates_pay_with_made_up_names(self):
        # The same shape as the user's loop, different names and
        # rates: 1 Alpha -> 6 Beta -> 3.6 Gamma -> 2.16 Alpha, +116%,
        # +2.32 Ex against ~2,232 gold in fees — pays.
        by_id = {it.item_id: it for it in _synthetic_items()}
        chain = evaluate_user_loop(by_id, "alpha", ["beta", "gamma", "alpha"],
                                   [6.0, 0.6, 0.6], 1.0)
        self.assertIsNotNone(chain)
        self.assertTrue(chain.profitable)
        self.assertAlmostEqual(chain.end_amount, 2.16, places=6)
        self.assertAlmostEqual(chain.gross_pct, 116.0, places=6)
        self.assertAlmostEqual(chain.profit_ex, 2.32, places=6)
        self.assertEqual(chain.basis, "your rates")

    def test_four_hop_loop_with_made_up_names(self):
        # The tester/evaluator is length-generic, not fixed at three
        # hops: 1 Alpha -> 3 Beta -> 9 Gamma -> 27 Delta -> 2.7 Alpha.
        by_id = {it.item_id: it for it in _synthetic_items()}
        chain = evaluate_user_loop(by_id, "alpha",
                                   ["beta", "gamma", "delta", "alpha"],
                                   [3.0, 3.0, 3.0, 0.1], 1.0)
        self.assertIsNotNone(chain)
        self.assertEqual(len(chain.hops), 4)
        self.assertTrue(chain.profitable)
        self.assertAlmostEqual(chain.end_amount, 2.7, places=6)
        self.assertAlmostEqual(chain.gross_pct, 170.0, places=6)


class ChainEngineTests(unittest.TestCase):
    def test_user_loop_at_live_mids_loses(self):
        by_id = {it.item_id: it for it in _live_items()}
        chain = evaluate_loop(_mid_legs(), 1.0, by_id, "live mid-prices")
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
            [("chaos", "exalted", 14.5),
             ("exalted", "chaos", 1.0 / 14.5)],
            1.0, by_id, "live mid-prices")
        self.assertIsNotNone(chain)
        self.assertFalse(chain.profitable)
        self.assertAlmostEqual(chain.gross_pct, 0.0, places=6)
        self.assertGreater(chain.est_gold_fee, 0)

    def test_limiting_leg_and_max_size(self):
        # Regal is the thinnest leg: 141.7 Divine/day against a Chaos
        # worth 0.058 Divine, so the loop caps at ~2443 Chaos.
        by_id = {it.item_id: it for it in _live_items()}
        chain = evaluate_loop(_mid_legs(), 1.0, by_id, "live mid-prices")
        self.assertIsNotNone(chain)
        self.assertEqual(chain.limiting_leg, "Exalted Orb → Regal Orb")
        self.assertAlmostEqual(chain.max_start_amount, 141.7 / (14.5 / 250.0), places=0)

    def test_invalid_loops_rejected(self):
        by_id = {it.item_id: it for it in _live_items()}
        # Unknown currency.
        self.assertIsNone(evaluate_user_loop(
            by_id, "chaos", ["exalted", "nope", "chaos"], [16.0, 1.0, 1.0 / 18.0], 1.0))
        # Not closed.
        self.assertIsNone(evaluate_user_loop(
            by_id, "chaos", ["exalted", "regal", "divine"], [16.0, 1.0, 1.0 / 18.0], 1.0))
        # Repeated currency.
        self.assertIsNone(evaluate_loop(
            [("chaos", "exalted", 14.5), ("exalted", "chaos", 1.0 / 14.5),
             ("chaos", "exalted", 14.5), ("exalted", "chaos", 1.0 / 14.5)],
            1.0, by_id, "live mid-prices"))
        # Zero rate.
        self.assertIsNone(evaluate_user_loop(
            by_id, "chaos", ["exalted", "regal", "chaos"], [16.0, 0.0, 1.0 / 18.0], 1.0))
        # Zero start amount.
        self.assertIsNone(evaluate_user_loop(
            by_id, "chaos", ["exalted", "regal", "chaos"], [16.0, 1.9, 1.0 / 18.0], 0.0))

    def test_gold_fee_grows_with_hops(self):
        by_id = {it.item_id: it for it in _live_items()}
        two = evaluate_loop(
            [("chaos", "exalted", 14.5), ("exalted", "chaos", 1.0 / 14.5)],
            1.0, by_id, "live mid-prices")
        three = evaluate_loop(_mid_legs(), 1.0, by_id, "live mid-prices")
        self.assertIsNotNone(two)
        self.assertIsNotNone(three)
        self.assertGreater(three.est_gold_fee, two.est_gold_fee)


if __name__ == "__main__":
    unittest.main()
