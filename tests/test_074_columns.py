"""0.7.4: table columns are user-resizable. The Advisor Ex column was
Fixed at 52px, so Mirror of Kalandra's "499,123" rendered as "499..."
with no way to widen it. Every non-stretch column is now Interactive,
columns the user has not dragged are fitted to their widest content
on each model reset, and dragged widths persist in QSettings."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from poe2_market_ml.ui.tabs import (
    fit_column_widths,
    make_view,
    persist_table_widths,
    restore_table_widths,
    save_table_widths,
)
from poe2_market_ml.ui.widgets import Col, RowModel, fmt_ex

_COLS = [
    Col("rank", "#", "num"),
    Col("name", "Item", "name"),
    Col("action", "Signal", "badge"),
    Col("ex", "Ex", "num", fmt_ex),
    Col("chaos", "Ch", "num", fmt_ex),
    Col("chg", "7d %", "num"),
]


def _rows():
    return [
        {"rank": 1, "name": "Mirror of Kalandra", "action": "FAST SELL",
         "ex": 499123.0, "chaos": 37400.0, "chg": 251.0},
        {"rank": 2, "name": "Chaos Orb", "action": "FAST SELL",
         "ex": 13.3, "chaos": 1.0, "chg": -15.6},
    ]


def _app():
    app = QApplication.instance() or QApplication([])
    return app


class ResizableColumnsTests(unittest.TestCase):
    def test_compact_columns_are_interactive_not_fixed(self):
        from PySide6.QtWidgets import QHeaderView
        _app()
        model = RowModel(_COLS)
        view, _ = make_view(model, badge_cols=(2,), stretch_col=1,
                            fixed_widths={0: 32, 2: 78, 3: 52, 4: 52, 5: 64})
        hdr = view.horizontalHeader()
        for c in (0, 2, 3, 4, 5):
            self.assertEqual(hdr.sectionResizeMode(c), QHeaderView.Interactive,
                             f"column {c} is not Interactive")
        self.assertEqual(hdr.sectionResizeMode(1), QHeaderView.Stretch)

    def test_fit_widens_ex_and_ch_to_show_full_values(self):
        _app()
        model = RowModel(_COLS)
        view, _ = make_view(model, badge_cols=(2,), stretch_col=1,
                            fixed_widths={0: 32, 2: 78, 3: 52, 4: 52, 5: 64})
        view.resize(1280, 760)
        view.show()
        QApplication.processEvents()
        model.set_rows(_rows())
        QApplication.processEvents()
        fm = view.fontMetrics()
        for col, text in ((3, "499,123"), (4, "37,400")):
            self.assertGreaterEqual(
                view.columnWidth(col), fm.horizontalAdvance(text) + 6,
                f"column {col} still truncates {text!r}: width={view.columnWidth(col)}")

    def test_manual_width_is_not_refitted(self):
        _app()
        model = RowModel(_COLS)
        view, _ = make_view(model, badge_cols=(2,), stretch_col=1,
                            fixed_widths={0: 32, 2: 78, 3: 52, 4: 52, 5: 64})
        view.show()
        model.set_rows(_rows())
        QApplication.processEvents()
        view.setColumnWidth(3, 150)
        QApplication.processEvents()
        # A later refresh must not shrink the user's 150px back.
        model.set_rows(_rows())
        QApplication.processEvents()
        self.assertEqual(view.columnWidth(3), 150)

    def test_sorting_still_works_after_making_columns_interactive(self):
        _app()
        model = RowModel(_COLS)
        view, proxy = make_view(model, badge_cols=(2,), stretch_col=1,
                                fixed_widths={0: 32, 2: 78, 3: 52, 4: 52, 5: 64})
        view.show()
        model.set_rows(_rows())
        QApplication.processEvents()
        view.sortByColumn(3, Qt.DescendingOrder)
        QApplication.processEvents()
        self.assertEqual(proxy.data(proxy.index(0, 1)), "Mirror of Kalandra")
        view.sortByColumn(3, Qt.AscendingOrder)
        QApplication.processEvents()
        self.assertEqual(proxy.data(proxy.index(0, 1)), "Chaos Orb")

    def test_widths_persist_and_restore(self):
        _app()
        settings = QSettings(str(Path(tempfile.mkdtemp()) / "t.ini"), QSettings.IniFormat)
        model = RowModel(_COLS)
        view, _ = make_view(model, badge_cols=(2,), stretch_col=1,
                            fixed_widths={0: 32, 2: 78, 3: 52, 4: 52, 5: 64},
                            settings=settings, widths_key="test")
        view.show()
        model.set_rows(_rows())
        QApplication.processEvents()
        view.setColumnWidth(3, 120)
        QApplication.processEvents()
        saved = settings.value("table_widths/test", type=str).split(",")
        self.assertEqual(int(saved[3]), 120)
        view2, _ = make_view(RowModel(_COLS), badge_cols=(2,), stretch_col=1,
                             fixed_widths={0: 32, 2: 78, 3: 52, 4: 52, 5: 64},
                             settings=settings, widths_key="test")
        self.assertEqual(view2.columnWidth(3), 120)

    def test_restored_widths_are_clamped(self):
        _app()
        settings = QSettings(str(Path(tempfile.mkdtemp()) / "t.ini"), QSettings.IniFormat)
        settings.setValue("table_widths/test", "2000,2000,2000,2000,2000,2000")
        model = RowModel(_COLS)
        view, _ = make_view(model, badge_cols=(2,), stretch_col=1,
                            fixed_widths={0: 32, 2: 78, 3: 52, 4: 52, 5: 64},
                            settings=settings, widths_key="test")
        widths = [view.columnWidth(c) for c in range(6)]
        self.assertTrue(all(w <= 240 for w in widths), widths)
        # The three restored columns hit the 720px cap; the rest stay at
        # their default minimum, so the whole table still fits a 1000px
        # window with room for the stretch column.
        self.assertLessEqual(sum(widths), 1000, widths)


class MarketMapTileHeightTests(unittest.TestCase):
    """A 59px tile must not show 3 text lines: the smoke audit needs
    3 lines * font height + 8px padding (62px), so the third line
    clipped at 1000x600. The tile label gate must use the button's
    fontMetrics, the same measure the audit uses — the stylesheet
    font-size does not change fontMetrics."""

    def test_short_tile_shows_at_most_two_lines(self):
        from poe2_market_ml.data.fetcher import MarketItem
        from poe2_market_ml.domain.marketmap import MapTile
        from poe2_market_ml.ui.widgets import TreemapView, _TreemapTileButton

        _app()
        view = TreemapView()
        item = MarketItem(item_id="perfect-exalted-orb", name="Perfect Exalted Orb",
                          category="Currency", primary_value_divine=0.2,
                          exalt_value=59.0, chaos_value=1.0,
                          volume_divine=100.0, max_volume_currency="Divine Orb",
                          max_volume_rate=1.0, total_change_7d=10.0)
        tile = MapTile(item=item, rect=(0, 0, 120, 59), change_7d=10.0)
        btn = _TreemapTileButton(view)
        # The gate must match the smoke audit's measure: 3 lines need
        # 3 * font height + 8px padding. One pixel below that, the
        # tile must drop to 2 lines. The threshold is computed from
        # the button's own fontMetrics, so the test holds whatever
        # font the environment provides.
        need = 3 * btn.fontMetrics().height() + 8
        view._label_button(btn, tile, 120, need - 1)
        self.assertLessEqual(btn.text().count("\n") + 1, 2, btn.text())
        # And a tile tall enough for 3 lines shows all three.
        btn2 = _TreemapTileButton(view)
        view._label_button(btn2, tile, 120, need + 4)
        self.assertEqual(btn2.text().count("\n") + 1, 3, btn2.text())


if __name__ == "__main__":
    unittest.main()
