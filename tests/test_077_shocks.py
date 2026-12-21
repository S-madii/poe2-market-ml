"""0.7.7 market-shock tests: shock detection, shock-day gate exclusion,
ranking/sell-plan fallback on a shock day, and the per-item volume spike.

Shock thresholds are calibrated, not guessed: on the league's first
week, ordinary days showed a median liquid move of ~15% and ~30% of
liquid items moving over 25%, so the thresholds (median > 30%, share
> 45%) sit at roughly double the ordinary level. The synthetic data
below mirrors that: calm days move a few percent, a shock day moves
most liquid items 40-60%.
"""
import math
import random
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from poe2_market_ml.data.fetcher import EXCHANGE_CATEGORIES, MarketItem
from poe2_market_ml.domain.ml_engine import (
    SHOCK_BIG_MOVE,
    SPIKE_SHRINK,
    SPIKE_THRESHOLD,
    WINDOW,
    PriceForecaster,
    _feature_matrix,
    _spike_shrink,
    detect_market_shock,
    spike_ratios,
    volume_spike_ratio,
)
from poe2_market_ml.domain.planner import plan_sales
from poe2_market_ml.data.storage import StashEntry


def _item(iid: str, cat: str = "Currency", volume: float = 50.0) -> MarketItem:
    return MarketItem(
        item_id=iid,
        name=iid,
        category=cat,
        primary_value_divine=0.04,
        exalt_value=10.0,
        chaos_value=0.8,
        volume_divine=volume,
        max_volume_currency="exalted",
        max_volume_rate=10.0,
        total_change_7d=0.0,
        sparkline=[],
    )


def _closes(start: float, daily_returns: list[float]) -> list[float]:
    out = [start]
    for r in daily_returns:
        out.append(out[-1] * (1.0 + r))
    return out


class VolumeSpikeTests(unittest.TestCase):
    def test_ratio_is_today_over_median_of_recent_days(self) -> None:
        self.assertAlmostEqual(volume_spike_ratio(30.0, [10.0] * 7), 3.0)
        self.assertAlmostEqual(volume_spike_ratio(10.0, [10.0] * 7), 1.0)
        self.assertAlmostEqual(volume_spike_ratio(5.0, [10.0] * 7), 0.5)

    def test_ratio_without_a_baseline_is_neutral(self) -> None:
        self.assertEqual(volume_spike_ratio(30.0, []), 1.0)
        self.assertEqual(volume_spike_ratio(0.0, [10.0] * 7), 1.0)
        self.assertEqual(volume_spike_ratio(30.0, [0.0, 0.0]), 1.0)

    def test_spike_ratios_align_with_training_samples(self) -> None:
        # 10 closes -> 9 returns -> 6 samples (WINDOW=3). The last
        # sample predicts the return on day 9, whose volume (40) is
        # 4x the median of the 7 days before it (10).
        volumes = [10.0] * 8 + [40.0, 40.0]
        ratios = spike_ratios(volumes)
        self.assertEqual(len(ratios), 6)
        self.assertAlmostEqual(ratios[-1], 4.0)
        self.assertAlmostEqual(ratios[0], 1.0)

    def test_spike_shrink_halves_only_spiked_forecasts(self) -> None:
        self.assertEqual(_spike_shrink(1.0), 1.0)
        self.assertEqual(_spike_shrink(1.99), 1.0)
        self.assertEqual(_spike_shrink(SPIKE_THRESHOLD), SPIKE_SHRINK)
        self.assertEqual(_spike_shrink(5.0), SPIKE_SHRINK)


class ShockDetectionTests(unittest.TestCase):
    def _series(self, shock_last_day: bool) -> tuple[dict, dict]:
        rng = random.Random(5)
        series, by_id = {}, {}
        for i in range(60):
            if shock_last_day:
                # calm days, then a shock on the latest day: most
                # liquid items move 40-60%.
                rets = [rng.uniform(-0.04, 0.04) for _ in range(10)]
                rets.append(rng.choice([-1, 1]) * rng.uniform(0.4, 0.6))
            else:
                rets = [rng.uniform(-0.04, 0.04) for _ in range(11)]
            iid = f"item-{i}"
            series[iid] = rets
            by_id[iid] = _item(iid, volume=50.0)
        return series, by_id

    def test_shock_day_fires_when_the_market_moves_together(self) -> None:
        series, by_id = self._series(shock_last_day=True)
        median_move, share, n, is_shock = detect_market_shock(series, by_id, age=0)
        self.assertTrue(is_shock)
        self.assertGreater(median_move, 0.30)
        self.assertGreater(share, SHOCK_BIG_MOVE)
        self.assertEqual(n, 60)

    def test_calm_day_does_not_fire(self) -> None:
        series, by_id = self._series(shock_last_day=False)
        _median, _share, _n, is_shock = detect_market_shock(series, by_id, age=0)
        self.assertFalse(is_shock)

    def test_thin_items_cannot_declare_a_shock(self) -> None:
        series, by_id = self._series(shock_last_day=True)
        for it in by_id.values():
            it.volume_divine = 0.01  # every item thin now
        _median, _share, n, is_shock = detect_market_shock(series, by_id, age=0)
        self.assertEqual(n, 0)
        self.assertFalse(is_shock)

    def test_too_few_liquid_items_is_not_a_shock(self) -> None:
        series, by_id = self._series(shock_last_day=True)
        small = {k: series[k] for k in list(series)[:5]}
        small_by = {k: by_id[k] for k in small}
        _median, _share, n, is_shock = detect_market_shock(small, small_by, age=0)
        self.assertEqual(n, 5)
        self.assertFalse(is_shock)


class ShockGateTests(unittest.TestCase):
    def _train(self, shock_last_day: bool) -> PriceForecaster:
        rng = random.Random(7)
        items, closes = [], {}
        for i in range(120):
            if shock_last_day:
                rets = [rng.uniform(-0.04, 0.04) for _ in range(10)]
                rets.append(rng.choice([-1, 1]) * rng.uniform(0.4, 0.6))
            else:
                rets = [rng.uniform(-0.04, 0.04) for _ in range(11)]
            iid = f"item-{i}"
            items.append(_item(iid, EXCHANGE_CATEGORIES[i % len(EXCHANGE_CATEGORIES)], volume=50.0))
            closes[iid] = _closes(1.0, rets)
        forecaster = PriceForecaster()
        forecaster.train(items, closes)
        return forecaster

    def test_shock_latest_day_marks_forecasts_unreliable(self) -> None:
        forecaster = self._train(shock_last_day=True)
        self.assertTrue(forecaster.report.trained)
        self.assertTrue(forecaster.report.shock_day)
        self.assertFalse(forecaster.report.forecasts_active)
        self.assertGreater(forecaster.report.shock_score, 0.30)

    def test_calm_latest_day_leaves_forecasts_alone(self) -> None:
        forecaster = self._train(shock_last_day=False)
        self.assertTrue(forecaster.report.trained)
        self.assertFalse(forecaster.report.shock_day)
        self.assertEqual(forecaster.report.shock_folds_skipped, 0)

    def test_shock_test_day_is_left_out_of_the_gate(self) -> None:
        # The newest fold (age 0) is a shock day, so the gate must not
        # count it: 3 folds exist, at most 2 are judged.
        forecaster = self._train(shock_last_day=True)
        self.assertGreaterEqual(forecaster.report.shock_folds_skipped, 1)
        self.assertLessEqual(len(forecaster.report.fold_gains), 2)
        self.assertEqual(len(forecaster.report.fold_gains),
                         len(forecaster.report.fold_maes))


class ShockFallbackTests(unittest.TestCase):
    def _forecasts(self, shock: bool) -> PriceForecaster:
        rng = random.Random(9)
        items, closes = [], {}
        for i in range(120):
            rets = [rng.uniform(-0.04, 0.04) for _ in range(10)]
            if shock:
                rets.append(rng.choice([-1, 1]) * rng.uniform(0.4, 0.6))
            else:
                rets.append(rng.uniform(-0.04, 0.04))
            iid = f"item-{i}"
            items.append(_item(iid, EXCHANGE_CATEGORIES[i % len(EXCHANGE_CATEGORIES)], volume=50.0))
            closes[iid] = _closes(1.0, rets)
        forecaster = PriceForecaster()
        forecaster.train(items, closes)
        return forecaster, items

    def test_sell_plan_ignores_forecasts_on_a_shock_day(self) -> None:
        shocked, items = self._forecasts(shock=True)
        by_id = {it.item_id: it for it in items}
        stash = [StashEntry("item-0", "item-0", 5, 0), StashEntry("item-1", "item-1", 5, 0),
                 StashEntry("item-2", "item-2", 5, 0)]
        # A shock-day plan must order exactly like a plan from a
        # forecaster that never proved itself (forecasts ignored).
        plan_shock = plan_sales(stash, by_id, shocked, 10.0)
        dead = PriceForecaster()  # never trained: useful=False
        plan_dead = plan_sales(stash, by_id, dead, 10.0)
        self.assertEqual([s.item.item_id for s in plan_shock.steps],
                         [s.item.item_id for s in plan_dead.steps])
        self.assertTrue(all("Forecast" not in s.reason for s in plan_shock.steps))

    def test_spiked_item_forecast_is_halved(self) -> None:
        # Two identical items except today's volume: one trades at its
        # usual level, the other at 4x. Same return history, so the
        # model sees the same price pattern; the spiked one's shipped
        # forecast must be the base prediction times the spike shrink.
        rng = random.Random(3)
        items, closes, volumes = [], {}, {}
        for i in range(120):
            rets = [rng.uniform(-0.04, 0.04) for _ in range(11)]
            iid = f"item-{i}"
            items.append(_item(iid, EXCHANGE_CATEGORIES[i % len(EXCHANGE_CATEGORIES)], volume=50.0))
            closes[iid] = _closes(1.0, rets)
            volumes[iid] = [50.0] * 12
        # item-0 spikes today: live volume 4x its daily median.
        items[0].volume_divine = 200.0
        forecaster = PriceForecaster()
        forecaster.train(items, closes, volumes)
        self.assertTrue(forecaster.report.trained)
        self.assertAlmostEqual(forecaster.volume_spike["item-0"], 4.0)
        self.assertAlmostEqual(forecaster.volume_spike["item-1"], 1.0)
        # Recompute the base prediction for item-0 from the fitted
        # model and check the shipped forecast is that times the shrink.
        series = forecaster._series(items, closes)
        feats = _feature_matrix(
            np.asarray(series["item-0"][-WINDOW:]).reshape(1, -1), items[0],
            np.asarray([math.log(4.0)]))
        base = float(np.clip(forecaster.model.predict(feats)[0] * forecaster.report.shrink, -0.35, 0.35))
        self.assertAlmostEqual(forecaster.forecasts["item-0"], base * SPIKE_SHRINK, places=6)
        self.assertNotEqual(forecaster.forecasts["item-0"], base)


if __name__ == "__main__":
    unittest.main()
