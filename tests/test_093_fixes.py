"""0.9.3: volume-spike forecast halving dropped, spike ratio kept as a
model feature.

Measured on real history (Dec 2026, the user's database): the spike
log-ratio feature helps — the walk-forward gate goes from FAIL +1.02%
without volumes to PASS +3.38% as shipped, direction accuracy 0.594
→ 0.682 — but the ×0.5 halving on top of the validated shrink hurts
every fold, and removing just the halving lifts mean gain to +7.50%.
So the halving is gone and the ratio is a feature only.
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
    SPIKE_THRESHOLD,
    WINDOW,
    PriceForecaster,
    _feature_matrix,
    spike_ratios,
)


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


def _trained_forecaster(spike_today: bool) -> PriceForecaster:
    """120 items, identical return history; item-0 either trades at its
    usual volume or at 4x today. Returns the trained forecaster."""
    rng = random.Random(3)
    items, closes, volumes = [], {}, {}
    for i in range(120):
        rets = [rng.uniform(-0.04, 0.04) for _ in range(11)]
        iid = f"item-{i}"
        items.append(_item(iid, EXCHANGE_CATEGORIES[i % len(EXCHANGE_CATEGORIES)], volume=50.0))
        closes[iid] = _closes(1.0, rets)
        volumes[iid] = [50.0] * 12
    if spike_today:
        items[0].volume_divine = 200.0
    forecaster = PriceForecaster()
    forecaster.train(items, closes, volumes)
    assert forecaster.report.trained
    return forecaster


class DropSpikeHalvingTests(unittest.TestCase):
    def test_spiked_forecast_is_model_times_validated_shrink_only(self) -> None:
        # The shipped forecast for a spiked item must be the model
        # output times the validated shrink, with no ×0.5 on top —
        # and the spike ratio must still be recorded.
        forecaster = _trained_forecaster(spike_today=True)
        self.assertAlmostEqual(forecaster.volume_spike["item-0"], 4.0)
        self.assertGreaterEqual(forecaster.volume_spike["item-0"], SPIKE_THRESHOLD)
        # Recompute the base prediction from the fitted model: same
        # windows and the same spike feature the forecast used. The
        # return history is rebuilt from the same seed as training,
        # so the series matches what the model was fitted on.
        items = [_item(f"item-{i}", EXCHANGE_CATEGORIES[i % len(EXCHANGE_CATEGORIES)],
                       volume=200.0 if i == 0 else 50.0) for i in range(120)]
        rng = random.Random(3)
        closes = {}
        for i in range(120):
            rets = [rng.uniform(-0.04, 0.04) for _ in range(11)]
            closes[f"item-{i}"] = _closes(1.0, rets)
        series = forecaster._series(items, closes)
        feats = _feature_matrix(
            np.asarray(series["item-0"][-WINDOW:]).reshape(1, -1), items[0],
            np.asarray([math.log(4.0)]))
        base = float(np.clip(forecaster.model.predict(feats)[0] * forecaster.report.shrink,
                             -0.35, 0.35))
        self.assertAlmostEqual(forecaster.forecasts["item-0"], base, places=6)

    def test_spike_ratio_still_reaches_the_model(self) -> None:
        # The ratio is still a feature column: the same windows give a
        # different feature row when the spike ratio differs, and the
        # per-sample ratios still align with the training samples.
        windows = np.asarray([[0.01, -0.02, 0.03]])
        item = _item("item-0")
        plain = _feature_matrix(windows, item, np.asarray([math.log(1.0)]))
        spiked = _feature_matrix(windows, item, np.asarray([math.log(4.0)]))
        # The spike column is the 13th feature (3 windows + 9 summaries
        # + liquidity + price level).
        self.assertAlmostEqual(plain[0, 12], 0.0)
        self.assertAlmostEqual(spiked[0, 12], math.log(4.0))
        volumes = [10.0] * 8 + [40.0, 40.0]
        self.assertAlmostEqual(spike_ratios(volumes)[-1], 4.0)


if __name__ == "__main__":
    unittest.main()
