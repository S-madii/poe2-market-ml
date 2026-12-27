"""0.9.2: Advisor table resizable via a vertical splitter, header
click sorts again, live chain table removed (tester kept).

Same scaffolding as test_091_fixes: the real MainWindow with a
mocked fetcher, so no network is touched. Thresholds are computed
from the widget's own fontMetrics, sectionSizeHint or row heights,
never from a hard-coded font size or pixel width.

QSettings and the database are isolated per test: the window's
QSettings is pointed at a scratch directory (a dragged split is
saved on every change, and the real user config must never see
test sizes).
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QPointF, QSettings, Qt
from PySide6.QtWidgets import QApplication

from poe2_market_ml.ui.theme import THEME, load_fonts


def _app():
    app = QApplication.instance() or QApplication([])
    load_fonts()
    return app


def _map_item(iid, name, cat, ex, vol):
    from poe2_market_ml.data.fetcher import MarketItem
    return MarketItem(iid, name, cat, ex / 250.0, ex, ex / 12.0, vol,
                      "exalted", ex, 1.0, [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0])


class _Base(unittest.TestCase):
    def setUp(self):
        # Point QSettings at a scratch dir for the duration of the
        # test; restore the standard config location afterwards.
        from PySide6.QtCore import QStandardPaths
        self._cfg = QStandardPaths.writableLocation(QStandardPaths.ConfigLocation)
        self._tmp = tempfile.mkdtemp()
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, self._tmp)

    def tearDown(self):
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, self._cfg)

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

    def _window_with_items(self):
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
        win.refresh_advisor()
        QApplication.processEvents()
        return win

    def _close(self, win):
        win._stop_workers()
        win.close()


class HeaderSortTests(unittest.TestCase):
    """0.9.2: a header click sorts again. The 0.9.1 grip header never
    emitted sectionPressed / sectionClicked — not because of its
    mouse handlers, but because a header installed with
    setHorizontalHeader defaults to sectionsClickable == False
    (QTableView only turns clicking on for the header it creates
    itself). These tests drive the header the way a real click does:
    press/release sent to the header's viewport."""

    def _table(self):
        from poe2_market_ml.ui.tabs import make_view
        from poe2_market_ml.ui.widgets import Col, RowModel
        cols = [Col("name", "Item", "name"), Col("ex", "Ex", "num"),
                Col("ch", "Ch", "num")]
        model = RowModel(cols)
        model.set_rows([
            {"name": "Alpha", "ex": 30.0, "ch": 3.0},
            {"name": "Beta", "ex": 10.0, "ch": 1.0},
            {"name": "Gamma", "ex": 20.0, "ch": 2.0},
        ])
        view, _proxy = make_view(model, stretch_col=0)
        view.resize(800, 400)
        view.show()
        QApplication.processEvents()
        return view

    def _click(self, hdr, x):
        # A real click arrives at the header's viewport; sendEvent to
        # the viewport delivers it to the header's handlers through
        # viewportEvent, exactly like the window system does.
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QMouseEvent
        y = hdr.height() // 2
        for typ in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
            ev = QMouseEvent(typ, QPointF(x, y), Qt.LeftButton,
                             Qt.LeftButton, Qt.NoModifier)
            QApplication.sendEvent(hdr.viewport(), ev)
        QApplication.processEvents()

    def _order(self, view):
        return [float(view.model().index(r, 1).data()) for r in range(3)]

    def test_click_sorts_ascending_then_descending(self):
        view = self._table()
        try:
            hdr = view.horizontalHeader()
            x = hdr.sectionPosition(1) + hdr.sectionSize(1) // 2
            self._click(hdr, x)
            self.assertEqual(hdr.sortIndicatorSection(), 1)
            self.assertEqual(hdr.sortIndicatorOrder(), Qt.AscendingOrder)
            self.assertEqual(self._order(view), [10.0, 20.0, 30.0],
                             "first click did not sort Ex ascending")
            self._click(hdr, x)
            self.assertEqual(hdr.sortIndicatorOrder(), Qt.DescendingOrder)
            self.assertEqual(self._order(view), [30.0, 20.0, 10.0],
                             "second click did not sort Ex descending")
        finally:
            view.close()

    def test_click_on_divider_does_not_sort(self):
        # A press on a divider starts a resize, not a sort: no
        # sectionClicked, indicator and row order unchanged.
        view = self._table()
        try:
            hdr = view.horizontalHeader()
            clicked: list[int] = []
            hdr.sectionClicked.connect(clicked.append)
            before = self._order(view)
            edge = hdr.sectionPosition(1)
            self._click(hdr, edge - 1)
            self.assertEqual(clicked, [], "divider click sorted")
            self.assertEqual(self._order(view), before,
                             "divider click changed the row order")
        finally:
            view.close()

    def test_drag_still_resizes_and_double_click_auto_fits(self):
        # The three gestures coexist on one header: drag a divider to
        # resize (clamped at the header's own width), double-click
        # the same divider to auto-fit it back.
        from PySide6.QtWidgets import QWidget
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QMouseEvent
        view = self._table()
        try:
            hdr = view.horizontalHeader()

            def send(kind, x):
                y = hdr.height() // 2
                if kind == "press":
                    ev = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(x, y),
                                     Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
                elif kind == "move":
                    ev = QMouseEvent(QEvent.Type.MouseMove, QPointF(x, y),
                                     Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
                elif kind == "release":
                    ev = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(x, y),
                                     Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
                else:  # dblclick
                    ev = QMouseEvent(QEvent.Type.MouseButtonDblClick, QPointF(x, y),
                                     Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
                QWidget.event(hdr, ev)

            start_w = view.columnWidth(1)
            edge = hdr.sectionPosition(2)
            send("press", edge - 1)
            send("move", edge + 119)
            send("release", edge + 119)
            QApplication.processEvents()
            widened = view.columnWidth(1)
            self.assertAlmostEqual(widened, start_w + 120, delta=2,
                                   msg="dragging the divider did not resize Ex")
            # Narrow it back past the header width: the drag must
            # stop at the header's own width, never below it.
            edge = hdr.sectionPosition(2)
            send("press", edge - 1)
            send("move", edge - 201)
            send("release", edge - 201)
            QApplication.processEvents()
            self.assertEqual(view.columnWidth(1), hdr.sectionSizeHint(1),
                             "dragging narrower clipped the Ex header")
            # Widen again, then double-click the divider: the column
            # auto-fits back to its content width.
            edge = hdr.sectionPosition(2)
            send("press", edge - 1)
            send("move", edge + 119)
            send("release", edge + 119)
            QApplication.processEvents()
            widened = view.columnWidth(1)
            edge = hdr.sectionPosition(2)
            send("dblclick", edge - 1)
            QApplication.processEvents()
            self.assertLess(view.columnWidth(1), widened,
                            "double-click on the divider did not auto-fit")
        finally:
            view.close()


class AdvisorSplitterTests(_Base):
    def test_table_shows_six_rows_and_splitter_drives_it(self):
        # 0.9.2: the Advisor table used to show ~3 rows at 1280x760
        # because Movers and Hot took the rest of the tab. The table
        # and the two cards are now in a vertical splitter, and the
        # table has a six-row floor measured from the view itself:
        # it must show at least 6 rows at 1280x760 (row height
        # measured from the widget itself), and moving the split
        # must move the table height with it.
        win = self._window_with_items()
        try:
            win.tabs.setCurrentIndex(0)
            win.resize(1280, 760)
            QApplication.processEvents()
            self.assertTrue(hasattr(win, "adv_vsplit"),
                            "Advisor has no vertical splitter")
            self.assertEqual(win.adv_vsplit.count(), 2)
            self.assertIs(win.adv_vsplit.widget(0), win.adv_split)
            self.assertIs(win.adv_vsplit.widget(1), win.adv_lower_scroll)
            row_h = win.adv_view.rowHeight(0)
            visible = win.adv_view.viewport().height() // row_h
            self.assertGreaterEqual(
                visible, 6,
                f"Advisor shows {visible} rows at 1280x760 "
                f"(viewport {win.adv_view.viewport().height()}px, row {row_h}px)")
            h0 = win.adv_view.height()
            total = sum(win.adv_vsplit.sizes())
            win.adv_vsplit.setSizes([total - 250, 250])
            QApplication.processEvents()
            self.assertLess(win.adv_view.height(), h0,
                            "moving the splitter did not shrink the table")
            # The split persists: save and reload round-trips it.
            win.adv_vsplit.setSizes([total - 200, 200])
            QApplication.processEvents()
            saved_sizes = win.adv_vsplit.sizes()
            state = win.adv_vsplit.saveState()
            win.adv_vsplit.setSizes([total - 60, 60])
            QApplication.processEvents()
            self.assertNotEqual(win.adv_vsplit.sizes(), saved_sizes)
            win.adv_vsplit.restoreState(state)
            QApplication.processEvents()
            self.assertEqual(win.adv_vsplit.sizes(), saved_sizes,
                             "splitter state did not round-trip")
            win._save_settings()
            self.assertIsNotNone(win.settings.value("adv_vsplit_state"),
                                 "splitter state was not saved to settings")
        finally:
            self._close(win)

    def test_movers_and_hot_stay_reachable_when_squeezed(self):
        # The lower pane keeps both cards — squeeze it to 60px and
        # they must scroll into reach instead of being cut off.
        win = self._window_with_items()
        try:
            win.tabs.setCurrentIndex(0)
            win.resize(1280, 760)
            QApplication.processEvents()
            lower = win.adv_lower_scroll.widget()
            self.assertEqual(lower.layout().count(), 2,
                             "lower pane does not hold Movers and Hot")
            total = sum(win.adv_vsplit.sizes())
            win.adv_vsplit.setSizes([total - 60, 60])
            QApplication.processEvents()
            self.assertGreater(
                win.adv_lower_scroll.verticalScrollBar().maximum(), 0,
                "squeezed lower pane does not scroll to Movers/Hot")
        finally:
            self._close(win)


class ChainTableRemovedTests(_Base):
    def test_no_live_table_but_tester_present_and_filled(self):
        # 0.9.2: the live chain table and its verdict line are gone;
        # the loop tester stays and its currency lists fill from the
        # live market when flips refresh.
        win = self._window_with_items()
        try:
            self.assertFalse(hasattr(win, "chain_model"),
                             "live chain table model still exists")
            self.assertFalse(hasattr(win, "chain_view"),
                             "live chain table view still exists")
            self.assertFalse(hasattr(win, "chain_verdict"),
                             "live chain verdict line still exists")
            win.tabs.setCurrentIndex(2)
            QApplication.processEvents()
            win.refresh_flips()
            QApplication.processEvents()
            self.assertGreater(win.chain_start.count(), 0,
                               "tester start list did not fill")
            self.assertEqual(len(win.chain_hops), 3)
            self.assertEqual(len(win.chain_rates), 3)
            self.assertTrue(hasattr(win, "chain_test_result"))
            # The tester still prices the user's loop at his rates.
            win.chain_start.setCurrentIndex(win.chain_start.findText("Chaos Orb"))
            win.chain_hops[0].setCurrentIndex(win.chain_hops[0].findText("Exalted Orb"))
            win.chain_hops[1].setCurrentIndex(win.chain_hops[1].findText("Regal Orb"))
            win.chain_rates[0].setValue(16.0)
            win.chain_rates[1].setValue(1.9)
            win.chain_rates[2].setValue(1.0 / 18.0)
            win._evaluate_chain_form()
            QApplication.processEvents()
            self.assertIn("Pays", win.chain_test_result.text(),
                          f"tester did not price the loop: {win.chain_test_result.text()!r}")
        finally:
            self._close(win)


if __name__ == "__main__":
    unittest.main()
