"""0.9.0: UI tests for the forecast range, hot items list, currency
chains and the poe2scout uniques price check.

Same scaffolding as test_080_ui: the real MainWindow with a mocked
fetcher, so no network is touched. Thresholds are computed from the
widget's own fontMetrics, never from a hard-coded font size.
"""
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from poe2_market_ml.ui.theme import THEME, load_fonts
from poe2_market_ml.ui.widgets import RowModel, Col


def _app():
    app = QApplication.instance() or QApplication([])
    load_fonts()
    return app


def _map_item(iid, name, cat, ex, vol):
    from poe2_market_ml.data.fetcher import MarketItem
    return MarketItem(iid, name, cat, ex / 250.0, ex, ex / 12.0, vol,
                      "exalted", ex, 1.0, [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0])


class _Base(unittest.TestCase):
    def _window(self):
        from unittest import mock

        from poe2_market_ml.data.fetcher import MarketData
        app = _app()
        app.setStyleSheet(THEME)
        self.addCleanup(app.setStyleSheet, "")
        fake = mock.Mock()
        fake.fetch_all.return_value = MarketData(items=[], rates={}, from_network=False, errors=[])
        patcher = mock.patch("poe2_market_ml.worker.PoeNinjaFetcher", return_value=fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        fallback = mock.patch("poe2_market_ml.worker.load_cached_market", return_value=None)
        fallback.start()
        self.addCleanup(fallback.stop)
        from poe2_market_ml.main import MainWindow
        win = MainWindow()
        win.show()
        QApplication.processEvents()
        return win

    def _window_with_items(self, forecaster=None):
        from poe2_market_ml.data.fetcher import MarketData
        win = self._window()
        items = [
            _map_item("chaos", "Chaos Orb", "Currency", 14.5, 397669.0),
            _map_item("divine", "Divine Orb", "Currency", 354.0, 150000.0),
            _map_item("exalted", "Exalted Orb", "Currency", 1.0, 200000.0),
            _map_item("regal", "Regal Orb", "Currency", 1.0, 141.7),
            _map_item("alchemy", "Orb of Alchemy", "Currency", 0.25, 5000.0),
            _map_item("chance", "Orb of Chance", "Currency", 0.9, 3000.0),
        ]
        rates = {"exalt_div": 0.004, "chaos_div": 0.048, "exalts_per_divine": 250.0,
                 "chaos_per_divine": 20.8, "exalts_per_chaos": 12.0}
        win.market = MarketData(items=items, rates=rates, from_network=True, errors=[])
        win.by_id = {it.item_id: it for it in items}
        if forecaster is not None:
            win.forecaster = forecaster
        win.refresh_advisor()
        QApplication.processEvents()
        return win

    def _window_with_many_currencies(self):
        """54 currencies with Regal Orb 31st by volume, like live data
        (141.7 Div/day), plus one below the chain search's 1.0 Div/day
        liquidity line — the tester lists every currency in the
        exchange data, liquid or not, so the fixture covers both."""
        win = self._window()
        items = [
            _map_item("chaos", "Chaos Orb", "Currency", 14.5, 397669.0),
            _map_item("divine", "Divine Orb", "Currency", 354.0, 350000.0),
            _map_item("exalted", "Exalted Orb", "Currency", 1.0, 17134.0),
        ]
        for i in range(27):
            items.append(_map_item(f"filler{i:02d}", f"Filler Orb {i:02d}", "Currency",
                                   0.5 + i * 0.1, 17000.0 - i * 600.0))
        items.append(_map_item("regal", "Regal Orb", "Currency", 1.0, 141.7))
        for i in range(22):
            items.append(_map_item(f"low{i:02d}", f"Low Orb {i:02d}", "Currency",
                                   0.3, 140.0 - i * 5.0))
        items.append(_map_item("dust", "Dust Orb", "Currency", 0.2, 0.5))
        ranked = sorted(items, key=lambda it: it.volume_divine, reverse=True)
        assert ranked.index(next(it for it in items if it.name == "Regal Orb")) == 30
        rates = {"exalt_div": 0.004, "chaos_div": 0.048, "exalts_per_divine": 250.0,
                 "chaos_per_divine": 20.8, "exalts_per_chaos": 12.0}
        from poe2_market_ml.data.fetcher import MarketData
        win.market = MarketData(items=items, rates=rates, from_network=True, errors=[])
        win.by_id = {it.item_id: it for it in items}
        win.refresh_advisor()
        QApplication.processEvents()
        return win

    def _window_with_synthetic_currencies(self):
        """Four made-up currencies and nothing else: the live chain
        search must work over these, with no built-in loop to fall
        back on — a market with no Chaos, Exalted, or Regal at all."""
        win = self._window()
        items = [
            _map_item("alpha", "Alpha Orb", "Currency", 2.0, 5000.0),
            _map_item("beta", "Beta Orb", "Currency", 0.5, 4000.0),
            _map_item("gamma", "Gamma Orb", "Currency", 1.0, 3000.0),
            _map_item("delta", "Delta Orb", "Currency", 0.25, 2000.0),
        ]
        rates = {"exalt_div": 0.004, "chaos_div": 0.048, "exalts_per_divine": 250.0,
                 "chaos_per_divine": 20.8, "exalts_per_chaos": 12.0}
        from poe2_market_ml.data.fetcher import MarketData
        win.market = MarketData(items=items, rates=rates, from_network=True, errors=[])
        win.by_id = {it.item_id: it for it in items}
        win.refresh_advisor()
        QApplication.processEvents()
        return win

    def _active_forecaster(self, spike=None):
        """A forecaster that behaves like a trained, useful model."""
        from poe2_market_ml.domain.ml_engine import PriceForecaster
        fc = PriceForecaster()
        fc.report.useful = True
        fc.report.residual_p10 = -0.10
        fc.report.residual_p90 = 0.14
        fc.forecasts = {"chaos": 0.04, "divine": 0.02, "exalted": 0.01,
                        "regal": -0.03, "alchemy": 0.0, "chance": 0.05}
        fc.volume_spike = spike or {}
        return fc

    def _close(self, win):
        win._stop_workers()
        win.close()


class RowModelTooltipTests(unittest.TestCase):
    def test_per_column_tip_beats_row_tip(self):
        _app()
        model = RowModel([Col("name", "Item"), Col("fc", "Fcst", "num")])
        model.set_rows([{"name": "Chaos Orb", "fc": 4.0,
                         "_tip": "row tip", "_tip_fc": "fc tip"}])
        idx_fc = model.index(0, 1)
        idx_name = model.index(0, 0)
        self.assertEqual(model.data(idx_fc, Qt.ToolTipRole), "fc tip")
        self.assertEqual(model.data(idx_name, Qt.ToolTipRole), "row tip")

    def test_row_tip_when_no_column_tip(self):
        _app()
        model = RowModel([Col("name", "Item"), Col("fc", "Fcst", "num")])
        model.set_rows([{"name": "Chaos Orb", "fc": 4.0, "_tip": "row tip"}])
        self.assertEqual(model.data(model.index(0, 1), Qt.ToolTipRole), "row tip")


class ForecastRangeTests(_Base):
    def test_detail_panel_shows_range_when_active(self):
        fc = self._active_forecaster()
        win = self._window_with_items(fc)
        try:
            rec = next(r for r in win.recs if r.item.item_id == "chaos")
            win._show_detail(rec)
            QApplication.processEvents()
            text = win.det_fields["Forecast 24h"].text()
            # +4.0% point, -10/+14 residuals -> -6.0% to +18.0%.
            self.assertIn("+4.0%", text)
            self.assertIn("80% range -6.0% to +18.0%", text)
            self.assertNotIn("info only", text)
        finally:
            self._close(win)

    def test_detail_panel_hides_range_when_info_only(self):
        win = self._window_with_items()
        try:
            rec = next(r for r in win.recs if r.item.item_id == "chaos")
            win._show_detail(rec)
            text = win.det_fields["Forecast 24h"].text()
            self.assertIn("info only", text)
            self.assertNotIn("80% range", text)
        finally:
            self._close(win)

    def test_advisor_fcst_tooltip_shows_range_when_active(self):
        fc = self._active_forecaster()
        win = self._window_with_items(fc)
        try:
            cols = [c.key for c in win.adv_model.cols]
            fc_col = cols.index("fc")
            row = next(i for i, r in enumerate(win.adv_model.rows)
                       if r["name"] == "Chaos Orb")
            tip = win.adv_model.data(win.adv_model.index(row, fc_col), Qt.ToolTipRole)
            self.assertIn("80% range -6.0% to +18.0%", tip)
            # The name cell keeps the plain row tooltip, not the range.
            name_tip = win.adv_model.data(win.adv_model.index(row, 0), Qt.ToolTipRole)
            self.assertNotIn("80% range", name_tip)
        finally:
            self._close(win)

    def test_advisor_fcst_tooltip_absent_when_info_only(self):
        win = self._window_with_items()
        try:
            cols = [c.key for c in win.adv_model.cols]
            fc_col = cols.index("fc")
            row = next(i for i, r in enumerate(win.adv_model.rows)
                       if r["name"] == "Chaos Orb")
            tip = win.adv_model.data(win.adv_model.index(row, fc_col), Qt.ToolTipRole)
            self.assertNotIn("80% range", tip)
        finally:
            self._close(win)


class HotItemsTests(_Base):
    def test_spiked_item_listed_with_multiple_and_halved(self):
        fc = self._active_forecaster(spike={"chaos": 3.2, "regal": 2.1})
        win = self._window_with_items(fc)
        try:
            self.assertTrue(win.hot_empty.isHidden())
            shown = [t.text() for cell, _, t in win.hot_rows if not cell.isHidden()]
            self.assertEqual(len(shown), 2)
            self.assertIn("Chaos Orb — 3.2× usual volume", shown[0])
            self.assertIn("forecast halved", shown[0])
            self.assertIn("Regal Orb — 2.1× usual volume", shown[1])
        finally:
            self._close(win)

    def test_no_spike_shows_empty_state(self):
        win = self._window_with_items()
        try:
            self.assertFalse(win.hot_empty.isHidden())
            self.assertTrue(all(cell.isHidden() for cell, _, _ in win.hot_rows))
        finally:
            self._close(win)

    def test_spike_below_threshold_not_listed(self):
        fc = self._active_forecaster(spike={"chaos": 1.5})
        win = self._window_with_items(fc)
        try:
            self.assertFalse(win.hot_empty.isHidden())
        finally:
            self._close(win)


class ChainsUiTests(_Base):
    def _open_flips_tab(self, win):
        # The flips tab is lazy (built on first visit); open it before
        # touching its widgets.
        win.tabs.setCurrentIndex(2)
        QApplication.processEvents()
        self.assertTrue(hasattr(win, "flip_view"))

    def test_live_table_never_profitable_at_mids(self):
        win = self._window_with_items()
        try:
            self._open_flips_tab(win)
            win.refresh_flips()
            QApplication.processEvents()
            self.assertTrue(win.chain_model.rows)
            self.assertTrue(all(r["verdict"] == "Loses" for r in win.chain_model.rows))
            self.assertIn("loses", win.chain_verdict.text().lower())
            self.assertIn("mid-prices", win.chain_verdict.text())
        finally:
            self._close(win)

    def test_tester_evaluates_user_loop(self):
        win = self._window_with_items()
        try:
            self._open_flips_tab(win)
            win.refresh_flips()
            QApplication.processEvents()
            # Defaults are the user's loop: 16 Ex per Chaos, 1.9 Regal
            # per Ex, 1/18 Chaos per Regal — pays at those rates.
            self.assertAlmostEqual(win.chain_rates[0].value(), 16.0)
            self.assertAlmostEqual(win.chain_rates[1].value(), 1.9)
            self.assertAlmostEqual(win.chain_rates[2].value(), 1 / 18, places=4)
            win._evaluate_chain_form()
            QApplication.processEvents()
            result = win.chain_test_result.text()
            self.assertIn("1.69", result)
            self.assertIn("Pays", result)
        finally:
            self._close(win)

    def test_tester_rejects_broken_loop(self):
        win = self._window_with_items()
        try:
            self._open_flips_tab(win)
            win.refresh_flips()
            QApplication.processEvents()
            # Hop 2 back to the start currency makes the loop repeat a
            # currency, which is not a simple cycle.
            win.chain_hops[1].setCurrentText("Chaos Orb")
            win._evaluate_chain_form()
            QApplication.processEvents()
            self.assertIn("not a loop", win.chain_test_result.text().lower())
        finally:
            self._close(win)

    def test_hop3_combo_shows_start_currency_disabled(self):
        # The third hop always returns to the start currency, so its
        # combo is not a choice: it shows the start currency and is
        # disabled. It used to stay empty after the combos were
        # rebuilt, looking like an unset field.
        win = self._window_with_items()
        try:
            self._open_flips_tab(win)
            win.refresh_flips()
            QApplication.processEvents()
            self.assertEqual(win.chain_hops[2].currentText(), "Chaos Orb")
            self.assertFalse(win.chain_hops[2].isEnabled())
            win.chain_start.setCurrentText("Divine Orb")
            QApplication.processEvents()
            self.assertEqual(win.chain_hops[2].currentText(), "Divine Orb")
        finally:
            self._close(win)

    def test_chain_rows_fit_at_both_sizes(self):
        # The loop column is the stretch column; every row's loop text
        # must fit its cell at both window sizes (fontMetrics-derived).
        win = self._window_with_items()
        try:
            self._open_flips_tab(win)
            win.refresh_flips()
            QApplication.processEvents()
            for width, height in ((1280, 760), (1000, 600)):
                win.resize(width, height)
                QApplication.processEvents()
                view = win.chain_view
                loop_col = 0
                fm = view.fontMetrics()
                for r in win.chain_model.rows:
                    need = fm.horizontalAdvance(r["loop"]) + 8
                    self.assertLessEqual(need, view.columnWidth(loop_col) + 8,
                                        f"loop {r['loop']!r} is clipped at {width}x{height}")
        finally:
            self._close(win)


    def test_every_currency_selectable_and_defaults_pay(self):
        # The tester combos list every currency in the exchange data —
        # no top-N cutoff, no liquidity line, no special-cased names.
        # Regal Orb ranks 31st of 54 by volume and Dust Orb sits below
        # the chain search's 1.0 Div/day liquidity line; both must be
        # selectable in every combo. The defaults still resolve to the
        # user's loop (Chaos -> Exalted -> Regal -> Chaos) instead of
        # silently falling back, and evaluating them pays at the
        # user's rates.
        win = self._window_with_many_currencies()
        try:
            self._open_flips_tab(win)
            win.refresh_flips()
            QApplication.processEvents()
            expected = {it.name for it in win.market.items
                        if it.category == "Currency"}
            self.assertEqual(len(expected), 54)
            for combo in [win.chain_start] + win.chain_hops:
                names = [combo.itemText(i) for i in range(combo.count())]
                self.assertEqual(set(names), expected,
                                 "tester combo does not list every currency")
                self.assertIn("Regal Orb", names)
                self.assertIn("Dust Orb", names)
            self.assertEqual(win.chain_start.currentText(), "Chaos Orb")
            self.assertEqual(win.chain_hops[0].currentText(), "Exalted Orb")
            self.assertEqual(win.chain_hops[1].currentText(), "Regal Orb")
            win._evaluate_chain_form()
            QApplication.processEvents()
            result = win.chain_test_result.text()
            self.assertIn("1.69", result)
            self.assertIn("Pays", result)
        finally:
            self._close(win)

    def test_live_search_has_no_built_in_loop(self):
        # The user's loop is only a test case, never a built-in: with
        # a market containing none of its currencies, the live table
        # and the verdict line still work, and mention only the
        # currencies that exist in the data.
        win = self._window_with_synthetic_currencies()
        try:
            self._open_flips_tab(win)
            win.refresh_flips()
            QApplication.processEvents()
            self.assertNotIn("Your loop", win.chain_verdict.text())
            self.assertIn("mid-prices", win.chain_verdict.text())
            self.assertTrue(win.chain_model.rows)
            allowed = {"Alpha Orb", "Beta Orb", "Gamma Orb", "Delta Orb"}
            for row in win.chain_model.rows:
                names = set(row["loop"].split(" → "))
                self.assertTrue(names <= allowed,
                                f"live row names a currency outside the data: {row['loop']}")
                self.assertNotIn("Chaos Orb", row["loop"])
                self.assertNotIn("Exalted Orb", row["loop"])
                self.assertNotIn("Regal Orb", row["loop"])
        finally:
            self._close(win)

    def test_chain_verdict_and_gold_columns_fit_headers(self):
        # The Verdict header was sliced at both sizes: it needs its
        # sectionSizeHint (header text + sort indicator + padding),
        # measured from the header itself, never a hard-coded width.
        win = self._window_with_items()
        try:
            self._open_flips_tab(win)
            win.refresh_flips()
            QApplication.processEvents()
            hdr = win.chain_view.horizontalHeader()
            for width, height in ((1280, 760), (1000, 600)):
                win.resize(width, height)
                QApplication.processEvents()
                for col, name in ((4, "~Gold"), (5, "Max"), (6, "Verdict")):
                    self.assertGreaterEqual(
                        win.chain_view.columnWidth(col), hdr.sectionSizeHint(col),
                        f"{name} header clipped at {width}x{height}")
        finally:
            self._close(win)


class PriceCheckColumnTests(_Base):
    def _open_price_check_tab(self, win):
        win.tabs.setCurrentIndex(5)
        QApplication.processEvents()

    def _pc_views(self, win):
        from PySide6.QtWidgets import QTableView
        out = {}
        for v in win.findChildren(QTableView):
            m = v.model()
            src = m.sourceModel() if hasattr(m, "sourceModel") else m
            if src is win.pc_hist_model:
                out["hist"] = v
            elif src is win.ex_model:
                out["ex"] = v
        return out

    def test_columns_fit_headers_and_stretch_keeps_room(self):
        # Recent Checks and Exchange ratios: every non-stretch column
        # must cover its header (sectionSizeHint, from the header
        # itself), and the stretch column must keep a usable width at
        # 1000x600 — it used to crush to the 25px section minimum.
        # The history table is empty here on purpose: with no rows the
        # content hint is 0, which is exactly when the old fit left
        # the 100px defaults in place.
        win = self._window_with_items()
        try:
            self._open_price_check_tab(win)
            win.refresh_exchange()
            QApplication.processEvents()
            views = self._pc_views(win)
            self.assertIn("hist", views)
            self.assertIn("ex", views)
            for width, height in ((1280, 760), (1000, 600)):
                win.resize(width, height)
                QApplication.processEvents()
                for view, stretch in ((views["hist"], 1), (views["ex"], 0)):
                    hdr = view.horizontalHeader()
                    for c in range(view.model().columnCount()):
                        if c == stretch:
                            continue
                        self.assertGreaterEqual(
                            view.columnWidth(c), hdr.sectionSizeHint(c),
                            f"col {c} header clipped at {width}x{height}")
                    self.assertGreater(
                        view.columnWidth(stretch), hdr.minimumSectionSize(),
                        f"stretch column crushed at {width}x{height}")
        finally:
            self._close(win)

    def test_advisor_names_still_fit_at_1280(self):
        # 0.9.1: the Advisor fit is header-aware now, and the stretch
        # floor plus horizontal scrolling is what keeps the names
        # fitting — the header-aware fit used to crush the Item column
        # to 25px, because its 11 non-stretch columns total ~840px of
        # header width against an 860px viewport at 1280x800. Same
        # condition as the smoke check: the first 20 names, icon
        # (~30px) plus cell padding, must fit the Item column.
        win = self._window_with_items()
        try:
            win.tabs.setCurrentIndex(0)
            QApplication.processEvents()
            win.resize(1280, 800)
            QApplication.processEvents()
            col_w = win.adv_view.columnWidth(1)
            fm = win.adv_view.fontMetrics()
            truncated = []
            for r in range(min(win.adv_view.model().rowCount(), 20)):
                name = win.adv_view.model().data(
                    win.adv_view.model().index(r, 1)) or ""
                if fm.horizontalAdvance(name) + 34 > col_w:
                    truncated.append(name)
            self.assertEqual(truncated, [],
                             f"advisor names truncated at 1280x800: {truncated}")
        finally:
            win._stop_workers()
            win.close()

    def test_manual_width_is_widened_when_it_clips_content(self):
        # The fit never shrinks a width the user chose, but it widens
        # one that clips its own content or header: a layout-driven
        # resize during tab build used to be saved as a user width,
        # freezing narrow columns no refresh could correct.
        _app()
        model = RowModel([Col("name", "Item"), Col("ex", "Ex", "num")])
        from poe2_market_ml.ui.tabs import make_view
        view, _ = make_view(model, stretch_col=0, fit_headers=True)
        view.show()
        model.set_rows([{"name": "Mirror of Kalandra", "ex": 499123.0}])
        QApplication.processEvents()
        fm = view.fontMetrics()
        need = fm.horizontalAdvance("499,123") + 6
        view.setColumnWidth(1, 30)
        QApplication.processEvents()
        model.set_rows([{"name": "Mirror of Kalandra", "ex": 499123.0}])
        QApplication.processEvents()
        self.assertGreaterEqual(view.columnWidth(1), need,
                                "clipped manual width was not widened")
        view.setColumnWidth(1, 200)
        QApplication.processEvents()
        model.set_rows([{"name": "Mirror of Kalandra", "ex": 499123.0}])
        QApplication.processEvents()
        self.assertEqual(view.columnWidth(1), 200,
                         "wider manual width must not shrink")


class ScoutUniquePriceCheckTests(_Base):
    def test_unique_shows_scout_price(self):
        from poe2_market_ml.platform.clipboard_watch import parse_item_text
        win = self._window_with_items()
        try:
            win.scout_prices = {"Polcirkeln": 0.0044}
            text = ("Item Class: Rings\nRarity: Unique\nPolcirkeln\nSapphire Ring\n--------\n"
                    "Item Level: 55\n")
            parsed = parse_item_text(text)
            self.assertIsNotNone(parsed)
            win._show_price_check(parsed)
            QApplication.processEvents()
            self.assertIn("poe2scout", win.pc_price.text())
            self.assertIn("poe2scout", win.pc_details.text())
        finally:
            self._close(win)

    def test_unique_without_scout_price_stays_unpriced(self):
        from poe2_market_ml.platform.clipboard_watch import parse_item_text
        win = self._window_with_items()
        try:
            text = ("Item Class: Rings\nRarity: Unique\nPolcirkeln\nSapphire Ring\n--------\n"
                    "Item Level: 55\n")
            win._show_price_check(parse_item_text(text))
            QApplication.processEvents()
            self.assertEqual(win.pc_price.text(), "No exchange price")
        finally:
            self._close(win)


if __name__ == "__main__":
    unittest.main()
