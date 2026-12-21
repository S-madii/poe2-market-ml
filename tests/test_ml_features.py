"""ML feature/interval tests + tab-shortcut keys.

The forecaster gained momentum/reversion/range/downside features, a
fixed category one-hot block, and an empirical 80% interval from
walk-forward residuals. These tests pin the feature width (it must not
depend on which categories are present), the interval ordering, and
the Ctrl+0 tenth-tab shortcut.
"""
import random
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from poe2_market_ml.config import TAB_SHORTCUT_KEYS
from poe2_market_ml.data.fetcher import EXCHANGE_CATEGORIES, MarketItem
from poe2_market_ml.domain.ml_engine import (
    CATEGORY_FEATURES,
    WINDOW,
    PriceForecaster,
    _feature_matrix,
)


def _item(iid: str, cat: str, spark: list[float]) -> MarketItem:
    return MarketItem(
        item_id=iid,
        name=iid,
        category=cat,
        primary_value_divine=0.04,
        exalt_value=10.0,
        chaos_value=0.8,
        volume_divine=50.0,
        max_volume_currency="exalted",
        max_volume_rate=10.0,
        total_change_7d=0.0,
        sparkline=spark,
    )


class FeatureMatrixTests(unittest.TestCase):
    def test_width_is_fixed_regardless_of_category(self) -> None:
        windows = np.zeros((2, WINDOW))
        known = _feature_matrix(windows, _item("a", "Currency", []))
        unknown = _feature_matrix(windows, _item("b", "FutureCategory", []))
        self.assertEqual(known.shape, unknown.shape)
        # WINDOW returns + mean/std/streak/momentum/reversion/range/
        # downside + liquidity + price level + volume-spike ratio +
        # one-hot categories.
        self.assertEqual(known.shape[1], WINDOW + 10 + len(EXCHANGE_CATEGORIES))

    def test_category_one_hot_marks_exactly_one_column(self) -> None:
        row = _feature_matrix(np.zeros((1, WINDOW)), _item("a", "Runes", []))[0]
        one_hot = row[-len(CATEGORY_FEATURES):]
        self.assertEqual(one_hot.sum(), 1.0)
        self.assertEqual(one_hot[CATEGORY_FEATURES.index("Runes")], 1.0)

    def test_unknown_category_is_all_zeros(self) -> None:
        row = _feature_matrix(np.zeros((1, WINDOW)), _item("a", "Nope", []))[0]
        self.assertEqual(row[-len(CATEGORY_FEATURES):].sum(), 0.0)


class ForecastIntervalTests(unittest.TestCase):
    def _trained(self) -> PriceForecaster:
        rng = random.Random(11)
        items = []
        for i in range(120):
            spark = [0.0]
            for _ in range(6):
                spark.append(spark[-1] + rng.uniform(-4.0, 4.0))
            items.append(_item(f"item-{i}", EXCHANGE_CATEGORIES[i % len(EXCHANGE_CATEGORIES)], spark))
        forecaster = PriceForecaster()
        forecaster.train(items)
        return forecaster

    def test_interval_brackets_point_forecast(self) -> None:
        forecaster = self._trained()
        self.assertTrue(forecaster.report.trained)
        self.assertLessEqual(forecaster.report.residual_p10, forecaster.report.residual_p90)
        low, high = forecaster.forecast_interval_pct("item-0")
        self.assertLessEqual(low, forecaster.forecast_pct("item-0"))
        self.assertLessEqual(forecaster.forecast_pct("item-0"), high)
        self.assertLess(low, high)  # real residuals have width

    def test_interval_collapses_before_training(self) -> None:
        forecaster = PriceForecaster()
        self.assertEqual(forecaster.forecast_interval_pct("missing"), (0.0, 0.0))


class TabShortcutTests(unittest.TestCase):
    def test_ten_tabs_tenth_is_ctrl_zero(self) -> None:
        self.assertEqual(len(TAB_SHORTCUT_KEYS), 10)
        self.assertEqual(TAB_SHORTCUT_KEYS[:9], tuple(str(i) for i in range(1, 10)))
        self.assertEqual(TAB_SHORTCUT_KEYS[9], "0")
        self.assertEqual(len(set(TAB_SHORTCUT_KEYS)), 10)


if __name__ == "__main__":
    unittest.main()
