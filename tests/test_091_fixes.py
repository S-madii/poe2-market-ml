"""0.9.1: Advisor headers fit, resize grips, shopping-list headers and
the remove button, and a diversified chain table.

Same scaffolding as test_090_features: the real MainWindow with a
mocked fetcher, so no network is touched. Thresholds are computed
from the widget's own fontMetrics or sectionSizeHint, never from a
hard-coded font size or pixel width.

QSettings and the database are isolated per test: the window's
QSettings is pointed at a scratch directory (a dragged column width
is saved on every resize, and the real user config must never see
test widths) and the shopping-list tests swap in a temporary
database, so no shopping entry ever lands in the user's real one.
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


class AdvisorHeaderFitTests(_Base):
    def _open_advisor_with_detail(self, win):
        # The user's screenshot had the detail panel open: that is the
        # narrowest the Advisor table gets at a given window size.
        win.tabs.setCurrentIndex(0)
        QApplication.processEvents()
        rec = next(r for r in win.recs if r.item.item_id == "chaos")
        win._show_detail(rec)
        QApplication.processEvents()

    def test_headers_fit_at_both_sizes(self):
        # Every Advisor column must cover its own header text
        # (sectionSizeHint, measured from the header itself) at
        # 1280x760 and at 1000x600, with the detail panel open — the
        # SIGNAL / CH / 7D / 7D% / FCST / LIQ headers the user circled
        # in red all clipped before this fix.
        win = self._window_with_items()
        try:
            self._open_advisor_with_detail(win)
            hdr = win.adv_view.horizontalHeader()
            for width, height in ((1280, 760), (1000, 600)):
                win.resize(width, height)
                QApplication.processEvents()
                for c in range(hdr.count()):
                    self.assertGreaterEqual(
                        win.adv_view.columnWidth(c), hdr.sectionSizeHint(c),
                        f"Advisor col {c} header clipped at {width}x{height}")
        finally:
            self._close(win)

    def test_item_floor_and_horizontal_scroll_at_1000(self):
        # At 1000x600 with the detail panel open the fitted columns
        # plus the Item floor do not fit the viewport: the table must
        # scroll horizontally instead of crushing Item. The floor is
        # recomputed here from the widget itself — widest Item cell
        # plus icon/padding, clamped — never a hard-coded width.
        win = self._window_with_items()
        try:
            self._open_advisor_with_detail(win)
            win.resize(1000, 600)
            QApplication.processEvents()
            view = win.adv_view
            floor = min(max(view.sizeHintForColumn(1) + 34, 120), 480)
            self.assertGreaterEqual(view.columnWidth(1), floor,
                                    "Item column crushed below its floor")
            self.assertGreater(view.horizontalScrollBar().maximum(), 0,
                               "Advisor table does not scroll at 1000x600")
        finally:
            self._close(win)


class ChainDiversityTests(_Base):
    def _live_items(self):
        return [
            _map_item("chaos", "Chaos Orb", "Currency", 14.5, 397669.0),
            _map_item("divine", "Divine Orb", "Currency", 354.0, 150000.0),
            _map_item("exalted", "Exalted Orb", "Currency", 1.0, 200000.0),
            _map_item("regal", "Regal Orb", "Currency", 1.0, 141.7),
            _map_item("alchemy", "Orb of Alchemy", "Currency", 0.25, 5000.0),
            _map_item("chance", "Orb of Chance", "Currency", 0.9, 3000.0),
        ]

    def _synthetic_items(self):
        return [
            _map_item("alpha", "Alpha Orb", "Currency", 2.0, 5000.0),
            _map_item("beta", "Beta Orb", "Currency", 0.5, 4000.0),
            _map_item("gamma", "Gamma Orb", "Currency", 1.0, 3000.0),
            _map_item("delta", "Delta Orb", "Currency", 0.25, 2000.0),
        ]

    def test_live_rows_are_diverse_and_biggest_first(self):
        # At mid-prices every loop's gross margin is ~0%, so the old
        # ranking filled the table with 2-hop Chaos loops. One best
        # loop per start currency, ranked by the biggest size the
        # volumes support, must give five rows over five different
        # start currencies, in non-increasing max-size order.
        from poe2_market_ml.domain.chains import diversify_chains, find_chains
        shown = diversify_chains(find_chains(self._live_items(), top_n=None), 5)
        self.assertEqual(len(shown), 5)
        starts = [c.start_name for c in shown]
        self.assertEqual(len(set(starts)), 5, f"rows share a start currency: {starts}")
        sizes = [c.max_start_amount or 0.0 for c in shown]
        self.assertEqual(sizes, sorted(sizes, reverse=True),
                         "rows are not biggest-size first")
        self.assertTrue(all(c.gross_pct == 0.0 or abs(c.gross_pct) < 0.01 for c in shown),
                        "a mid-priced loop shows a non-zero gross")

    def test_synthetic_market_gives_one_row_per_start(self):
        # Four made-up currencies, five slots: three distinct starts
        # plus fill rows. Delta never starts a recorded loop — every
        # cycle containing it also contains a more liquid currency,
        # and cycles are recorded starting at their most liquid
        # member — so three starts is all four currencies can give.
        from poe2_market_ml.domain.chains import diversify_chains, find_chains
        shown = diversify_chains(find_chains(self._synthetic_items(), top_n=None), 5)
        self.assertEqual(len(shown), 5)
        self.assertEqual(len({c.start_name for c in shown}), 3)

    def test_ui_table_shows_varied_start_currencies(self):
        win = self._window_with_items()
        try:
            win.tabs.setCurrentIndex(2)
            QApplication.processEvents()
            win.refresh_flips()
            QApplication.processEvents()
            self.assertTrue(win.chain_model.rows)
            starts = {r["loop"].split(" → ")[0] for r in win.chain_model.rows}
            self.assertGreaterEqual(len(starts), 2,
                                    f"chain table rows all start at one currency: {starts}")
            self.assertTrue(all("max" in r and r["max"] >= 0 for r in win.chain_model.rows))
            self.assertIn("mid-prices", win.chain_verdict.text())
            self.assertIn("loses", win.chain_verdict.text().lower())
            # The table shows the diversify order, biggest size first:
            # a fresh table sorts by column 0 descending in this Qt
            # build, which would show the smallest loop first.
            first_loop = win.chain_view.model().data(
                win.chain_view.model().index(0, 0))
            self.assertEqual(first_loop, win.chain_model.rows[0]["loop"],
                             "chain table does not show the biggest loop first")
        finally:
            self._close(win)


class ResizeGripTests(_Base):
    def _send(self, hdr, kind, x):
        # Drive the header through QWidget.event(), not QTest: a
        # synthetic press sent with QTest or sendEvent never reaches
        # QHeaderView.mousePressEvent in this Qt build (verified: the
        # native header drag fails the same way, while a plain
        # QWidget dispatches fine and QWidget.event() dispatches to
        # the header's handler). The dispatch path is Qt's job; what
        # this test proves is the grip logic itself — boundary
        # detection, drag math, the header-width clamp, release.
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtWidgets import QWidget
        y = hdr.height() // 2
        if kind == "press":
            ev = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(x, y),
                             Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        elif kind == "move":
            ev = QMouseEvent(QEvent.Type.MouseMove, QPointF(x, y),
                             Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
        else:
            ev = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(x, y),
                             Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        QWidget.event(hdr, ev)

    def test_drag_boundary_widens_and_clamps(self):
        # Dragging the divider between Signal (col 2) and Ex (col 3)
        # by +30px must widen Signal by ~30px; dragging it back by
        # 200px must stop at the column's own header width, never
        # below it — a dragged column can never clip its own header.
        win = self._window_with_items()
        try:
            win.tabs.setCurrentIndex(0)
            win.resize(1280, 760)
            QApplication.processEvents()
            hdr = win.adv_view.horizontalHeader()
            y = hdr.height() // 2
            start_w = win.adv_view.columnWidth(2)
            edge = hdr.sectionPosition(3)
            self._send(hdr, "press", edge - 1)
            self._send(hdr, "move", edge + 29)
            self._send(hdr, "release", edge + 29)
            QApplication.processEvents()
            self.assertAlmostEqual(win.adv_view.columnWidth(2), start_w + 30, delta=2,
                                   msg="dragging the divider did not resize Signal")
            edge = hdr.sectionPosition(3)
            self._send(hdr, "press", edge - 1)
            self._send(hdr, "move", edge - 201)
            self._send(hdr, "release", edge - 201)
            QApplication.processEvents()
            self.assertEqual(win.adv_view.columnWidth(2), hdr.sectionSizeHint(2),
                             "dragging narrower clipped the Signal header")
        finally:
            self._close(win)

    def test_grip_header_installed_on_tables(self):
        from poe2_market_ml.ui.tabs import ResizeGripHeader
        win = self._window_with_items()
        try:
            win.tabs.setCurrentIndex(4)
            QApplication.processEvents()
            self.assertIsInstance(win.adv_view.horizontalHeader(), ResizeGripHeader)
            self.assertIsInstance(win.shop_table.horizontalHeader(), ResizeGripHeader)
        finally:
            self._close(win)


class ShoppingListTests(_Base):
    def _window_with_shopping_entry(self):
        # Swap in a temporary database before adding the entry, so
        # the shopping row never touches the user's real database.
        from poe2_market_ml.data.storage import MarketDatabase
        win = self._window_with_items()
        tmp_db = Path(tempfile.mkdtemp()) / "test.db"
        win.db = MarketDatabase(tmp_db)
        win.db.upsert_shopping(win.league, "chaos", "Chaos Orb", 1)
        win.tabs.setCurrentIndex(4)
        QApplication.processEvents()
        win.refresh_shopping()
        QApplication.processEvents()
        return win

    def test_headers_fit_at_both_sizes(self):
        # "Total (Ex)" clipped to "TAL (E" and "Verdict" to "RDI"
        # because the columns were fitted to their contents ("317",
        # "DIP") with no room for the header text. Every column must
        # cover its header (sectionSizeHint, from the header itself).
        win = self._window_with_shopping_entry()
        try:
            self.assertEqual(win.shop_table.rowCount(), 1)
            hdr = win.shop_table.horizontalHeader()
            for width, height in ((1280, 760), (1000, 600)):
                win.resize(width, height)
                QApplication.processEvents()
                for c in range(hdr.count()):
                    self.assertGreaterEqual(
                        win.shop_table.columnWidth(c), hdr.sectionSizeHint(c),
                        f"shop col {c} header clipped at {width}x{height}")
        finally:
            self._close(win)

    def test_remove_button_shows_a_glyph(self):
        # The remove button used "✕" (U+2715), which is in neither
        # bundled font, so it rendered as a solid red block. It now
        # reads "×" (U+00D7), and the button drops the theme's 16px
        # horizontal padding, which left a 32px-wide button zero room
        # for its glyph. Assert the text and that the glyph actually
        # paints: the × is drawn in the Danger-button text colour on
        # the dark-red background, so the grabbed button must contain
        # pixels clearly brighter than its own background. Mirrors the
        # smoke test's spin-box gold-arrow pixel check.
        win = self._window_with_shopping_entry()
        try:
            btn = win.shop_table.cellWidget(0, 5)
            self.assertIsNotNone(btn)
            self.assertEqual(btn.text(), "×")
            self.assertTrue(btn.toolTip())
            img = btn.grab().toImage()
            bg = img.pixelColor(0, 0).red()
            light = 0
            for x in range(img.width()):
                for y in range(img.height()):
                    if img.pixelColor(x, y).red() > bg + 40:
                        light += 1
            self.assertGreater(light, 4,
                               "remove button shows no visible glyph")
        finally:
            self._close(win)


if __name__ == "__main__":
    unittest.main()
