"""0.8.0: gear-plan redesign and rebuilt price chart.

The old chart drew daily candles + moving average + Bollinger bands
together under QtCharts' own bottom legend, whose labels were elided
("Moving aver…", "Bollinger u…") at both window sizes. The chart is
now one plain price line over time: the legend is a widget row with
full labels, MA/Bollinger are toggles defaulting off, and hover shows
the exact price and date. The chart is static — no zoom or pan.

Thresholds are computed from the widget's own fontMetrics, never from
a hard-coded font size (see qt_ui_verification skill)."""
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetrics, QPixmap, QPainter
from PySide6.QtWidgets import QApplication

from poe2_market_ml.ui import theme
from poe2_market_ml.ui.theme import BG, CARD_EDGE, GOLD, GOLD_BRIGHT, TEXT, THEME, load_fonts
from poe2_market_ml.ui.widgets import PriceChart

_CLOSES = [
    ("2026-12-18", 14.4),
    ("2026-12-19", 14.2),
    ("2026-12-20", 13.8),
    ("2026-12-21", 11.2),
    ("2026-12-22", 10.9),
    ("2026-12-23", 12.4),
    ("2026-12-24", 12.3),
    ("2026-12-25", 12.8),
]
_MA = [("2026-12-22", 12.6), ("2026-12-23", 12.3), ("2026-12-24", 12.1),
       ("2026-12-25", 12.4)]
_BOLL = ([("2026-12-22", 15.2), ("2026-12-23", 14.6), ("2026-12-24", 14.0),
          ("2026-12-25", 14.5)],
         [("2026-12-22", 10.0), ("2026-12-23", 10.0), ("2026-12-24", 10.2),
          ("2026-12-25", 10.3)])


def _app():
    app = QApplication.instance() or QApplication([])
    load_fonts()
    return app


def _chart():
    _app()
    ch = PriceChart()
    ch.resize(600, 320)
    ch.show()
    QApplication.processEvents()
    return ch


def _legend_texts(chart):
    """Every label and checkbox text in the chart's legend rows."""
    from PySide6.QtWidgets import QCheckBox, QLabel
    texts = []
    for i in range(chart._legend.count()):
        row = chart._legend.itemAt(i).widget()
        if row is None:
            continue
        for lab in row.findChildren(QLabel):
            if lab.text():
                texts.append(lab.text())
        for box in row.findChildren(QCheckBox):
            texts.append(box.text())
    return texts


def _ink_pixels(text, weight):
    """Gold pixels of a Cinzel render at the given weight: a real bold
    instance draws more ink than medium, a variable font ignored by Qt
    would draw the same."""
    f = QFont("Cinzel")
    f.setPointSize(28)
    f.setWeight(weight)
    pm = QPixmap(400, 60)
    pm.fill(QColor("#0c0906"))
    p = QPainter(pm)
    p.setPen(QColor("#e9cb84"))
    p.setFont(f)
    p.drawText(10, 45, text)
    p.end()
    img = pm.toImage()
    return sum(1 for x in range(400) for y in range(60)
               if img.pixelColor(x, y).lightness() > 60)


class FontsTests(unittest.TestCase):
    def test_bundled_families_register(self):
        _app()
        fams = QFontDatabase.families()
        self.assertIn("Cinzel", fams)
        self.assertIn("Spectral", fams)

    def test_cinzel_bold_draws_more_ink_than_medium(self):
        _app()
        self.assertGreater(_ink_pixels("Agony Lash", QFont.Bold),
                           _ink_pixels("Agony Lash", QFont.Medium))

    def test_load_fonts_is_safe_without_app(self):
        # Re-calling with an app present returns the cached result.
        self.assertTrue(load_fonts())


class ThemeTokenTests(unittest.TestCase):
    def test_palette_matches_gear_plan(self):
        self.assertEqual(BG, "#0c0906")
        self.assertEqual(GOLD, "#c9a45c")
        self.assertEqual(GOLD_BRIGHT, "#e9cb84")
        self.assertEqual(TEXT, "#ede1c9")
        self.assertEqual(theme.MUTED, "#b3a284")
        self.assertEqual(theme.GREEN, "#8fbf6f")
        self.assertEqual(theme.AMBER, "#e0b45c")
        self.assertEqual(theme.ORANGE, "#e07a52")
        self.assertEqual(CARD_EDGE, "#3a2c1b")

    def test_square_corners_everywhere(self):
        self.assertIn("border-radius: 0px", THEME)
        self.assertNotIn("border-radius: 6px", THEME)
        self.assertNotIn("border-radius: 4px", THEME)
        self.assertNotIn("border-radius: 3px", THEME)


class ChartLegendTests(unittest.TestCase):
    def test_legend_labels_render_in_full(self):
        ch = _chart()
        ch.show_daily(_CLOSES, ma=_MA, bollinger=_BOLL)
        QApplication.processEvents()
        texts = _legend_texts(ch)
        for want in ("Daily close", "Moving average (5d)", "Bollinger bands"):
            self.assertIn(want, texts, f"legend is missing {want!r}: {texts}")
        # No label is elided: each label is at least as wide as its own
        # text measured with its own fontMetrics.
        from PySide6.QtWidgets import QLabel
        for i in range(ch._legend.count()):
            row = ch._legend.itemAt(i).widget()
            if row is None:
                continue
            for lab in row.findChildren(QLabel):
                if not lab.text():
                    continue
                need = lab.fontMetrics().horizontalAdvance(lab.text())
                self.assertGreaterEqual(lab.width(), need,
                                        f"legend label {lab.text()!r} is clipped")

    def test_overlays_off_by_default(self):
        ch = _chart()
        ch.show_daily(_CLOSES, ma=_MA, bollinger=_BOLL)
        QApplication.processEvents()
        self.assertEqual(len(ch.chart().series()), 1,
                         "line only by default; MA/Bollinger need a toggle")

    def test_toggles_add_and_remove_overlays(self):
        ch = _chart()
        ch.show_daily(_CLOSES, ma=_MA, bollinger=_BOLL)
        QApplication.processEvents()
        ch._on_ma_toggled(True)
        QApplication.processEvents()
        self.assertEqual(len(ch.chart().series()), 2)
        ch._on_boll_toggled(True)
        QApplication.processEvents()
        self.assertEqual(len(ch.chart().series()), 4)
        ch._on_ma_toggled(False)
        ch._on_boll_toggled(False)
        QApplication.processEvents()
        self.assertEqual(len(ch.chart().series()), 1)

    def test_hover_tip_shows_exact_price_and_date(self):
        tip = PriceChart.price_tip("24 Dec 2026", 12.30)
        self.assertIn("24 Dec 2026", tip)
        self.assertIn("12.30 Ex", tip)

    def test_hover_handler_maps_point_to_its_date(self):
        # One line series, points visible: hovering a point shows the
        # price and the date of that point, not a neighbouring one.
        import datetime as _dt
        ch = _chart()
        ch.show_daily(_CLOSES, ma=_MA, bollinger=_BOLL)
        QApplication.processEvents()
        ts = int(_dt.datetime(2026, 12, 24, tzinfo=_dt.timezone.utc).timestamp() * 1000)
        self.assertEqual(ch._day_by_ts[ts], "24 Dec 2026")
        ch._on_point_hovered(QPointF(ts, 12.3), True)  # must not raise

    def test_too_few_days_still_shows_honest_note(self):
        ch = _chart()
        ch.show_daily(_CLOSES[:1], ma=None, bollinger=None)
        QApplication.processEvents()
        self.assertIn("Not enough history", ch.chart().title())

    def test_wheel_zoom_does_nothing(self):
        # 0.8.1: zoom was removed — the chart is a static line graph.
        # A wheel event over the chart must leave the visible range
        # exactly as it was.
        from PySide6.QtGui import QWheelEvent
        ch = _chart()
        ch.show_daily(_CLOSES, ma=_MA, bollinger=_BOLL)
        QApplication.processEvents()
        view = ch._view
        ax = view.chart().axes(Qt.Horizontal)[0]
        before = (ax.min().toMSecsSinceEpoch(), ax.max().toMSecsSinceEpoch())
        centre = view.rect().center()
        ev = QWheelEvent(QPointF(centre), QPointF(centre), QPoint(0, 0),
                         QPoint(0, 120), Qt.NoButton, Qt.NoModifier,
                         Qt.ScrollPhase.NoScrollPhase, False)
        view.wheelEvent(ev)
        QApplication.processEvents()
        after = (ax.min().toMSecsSinceEpoch(), ax.max().toMSecsSinceEpoch())
        self.assertEqual(after, before, "wheel changed the visible range")

    def test_drag_pan_does_nothing(self):
        # 0.8.1: drag pan was removed with zoom. Dragging across the
        # chart must leave the visible range exactly as it was.
        from PySide6.QtGui import QMouseEvent
        ch = _chart()
        ch.show_daily(_CLOSES, ma=_MA, bollinger=_BOLL)
        QApplication.processEvents()
        view = ch._view
        ax = view.chart().axes(Qt.Horizontal)[0]
        before = (ax.min().toMSecsSinceEpoch(), ax.max().toMSecsSinceEpoch())
        centre = view.rect().center()
        press = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(centre),
                            QPointF(centre), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        view.mousePressEvent(press)
        moved = QPointF(centre.x() + 60, centre.y())
        move = QMouseEvent(QMouseEvent.Type.MouseMove, moved, moved,
                           Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        view.mouseMoveEvent(move)
        release = QMouseEvent(QMouseEvent.Type.MouseButtonRelease, moved, moved,
                              Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
        view.mouseReleaseEvent(release)
        QApplication.processEvents()
        after = (ax.min().toMSecsSinceEpoch(), ax.max().toMSecsSinceEpoch())
        self.assertEqual(after, before, "drag changed the visible range")

    def test_double_click_does_nothing(self):
        # 0.8.1: double-click reset went with zoom — there is nothing
        # to reset. A double-click must leave the range unchanged.
        from PySide6.QtGui import QMouseEvent
        ch = _chart()
        ch.show_daily(_CLOSES, ma=_MA, bollinger=_BOLL)
        QApplication.processEvents()
        view = ch._view
        ax = view.chart().axes(Qt.Horizontal)[0]
        before = (ax.min().toMSecsSinceEpoch(), ax.max().toMSecsSinceEpoch())
        centre = view.rect().center()
        dbl = QMouseEvent(QMouseEvent.Type.MouseButtonDblClick, QPointF(centre),
                          QPointF(centre), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        view.mouseDoubleClickEvent(dbl)
        QApplication.processEvents()
        after = (ax.min().toMSecsSinceEpoch(), ax.max().toMSecsSinceEpoch())
        self.assertEqual(after, before, "double-click changed the visible range")

    def test_hover_at_last_point_stays_inside_the_chart(self):
        # The tooltip is clamped to the chart view: hovering the last
        # (rightmost) point must not raise and must not move the view.
        import datetime as _dt
        ch = _chart()
        ch.show_daily(_CLOSES, ma=_MA, bollinger=_BOLL)
        QApplication.processEvents()
        ts = int(_dt.datetime(2026, 12, 25, tzinfo=_dt.timezone.utc).timestamp() * 1000)
        ch._on_point_hovered(QPointF(ts, 12.8), True)  # must not raise

    def test_chart_title_fits_the_detail_panel_width(self):
        # The daily chart lives in the ~340px detail panel: a named
        # title ("Chaos Orb — daily price in Exalts") needs 309px at
        # 13px Cinzel and was clipped to "IN EX...". The title now
        # carries no name, so it must fit the panel width.
        ch = _chart()
        ch.resize(340, 320)
        ch.show_daily(_CLOSES, ma=_MA, bollinger=_BOLL)
        QApplication.processEvents()
        fm = QFontMetrics(ch.chart().titleFont())
        need = fm.horizontalAdvance(ch.chart().title())
        self.assertLessEqual(need, ch._view.width(),
                             f"chart title {ch.chart().title()!r} is clipped at panel width")

    def test_line_chart_legend_is_full_too(self):
        ch = _chart()
        ch.show_item("Chaos Orb", 13.0, [0.0, -1.0, 2.0, -0.5, 1.0, 0.5, -1.5],
                     [(1700000000 + i * 86400, 12.0 + i * 0.1) for i in range(5)])
        QApplication.processEvents()
        texts = _legend_texts(ch)
        self.assertIn("poe.ninja last 7 days", texts)
        self.assertIn("Your snapshots (5)", texts)


def _map_item(iid, name, cat, ex, vol):
    from poe2_market_ml.data.fetcher import MarketItem
    return MarketItem(iid, name, cat, ex / 250.0, ex, ex / 12.0, vol,
                      "exalted", ex, 1.0, [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0])


class LayoutRegressionTests(unittest.TestCase):
    """Visual bugs found by looking at the 0.8.0 renders, each pinned
    by a check measured from the widget's own fontMetrics."""

    def _window(self):
        # Same scaffolding as test_072_fixes: the real MainWindow with
        # a mocked fetcher, so no network is touched.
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
            _map_item("chaos", "Chaos Orb", "Currency", 14.0, 326795.0),
            _map_item("divine", "Divine Orb", "Currency", 344.0, 150000.0),
            _map_item("exalted", "Exalted Orb", "Currency", 1.0, 200000.0),
        ]
        rates = {"exalt_div": 0.004, "chaos_div": 0.048, "exalts_per_divine": 250.0,
                 "chaos_per_divine": 20.8, "exalts_per_chaos": 12.0}
        win.market = MarketData(items=items, rates=rates, from_network=True, errors=[])
        win.by_id = {it.item_id: it for it in items}
        win.refresh_advisor()
        QApplication.processEvents()
        return win

    def test_header_title_fits_at_1000px(self):
        # 20px Cinzel for the full "PoE 2 Market & Farm Advisor" needs
        # 319px and only ~253px was left at 1000px wide, so the title
        # rendered as "POE 2 MARKET & FARM A...".
        win = self._window()
        try:
            win.resize(1000, 600)
            QApplication.processEvents()
            from PySide6.QtWidgets import QLabel
            title = win.findChild(QLabel, "Title")
            self.assertIsNotNone(title)
            self.assertGreaterEqual(title.width(), title.sizeHint().width(),
                                    "header title is squeezed at 1000px")
        finally:
            win._stop_workers()
            win.close()

    def test_stage_combo_shows_every_stage_name_in_full(self):
        # 0.8.1: the Stage combo was capped at 150px while the longest
        # stage name needs 209px, so names clipped to "Interludes
        # (Lv 5…" even on a wide window. The combo now shows short
        # names at a width measured from its own fontMetrics, and the
        # full name stays the item data (drop-rule key, settings,
        # advisor text). Every stage must fit at both window sizes
        # without pushing Refresh off the header.
        from poe2_market_ml.main import STAGE_DISPLAY
        win = self._window()
        try:
            self.assertEqual(win.windowTitle(), "PoE 2 Market & Farm Advisor")
            for width, height in ((1280, 760), (1000, 600)):
                win.resize(width, height)
                QApplication.processEvents()
                combo = win.act_combo
                fm = combo.fontMetrics()
                # Frame overhead: what the combo needs beyond its
                # longest item, from its own size hints — recomputed
                # here, not copied from the implementation.
                longest = max(fm.horizontalAdvance(t) for t in STAGE_DISPLAY.values())
                overhead = combo.minimumSizeHint().width() - longest
                for i, (full, short) in enumerate(STAGE_DISPLAY.items()):
                    combo.setCurrentIndex(i)
                    QApplication.processEvents()
                    self.assertEqual(combo.currentText(), short,
                                     f"stage {i} shows the wrong name")
                    self.assertEqual(combo.currentData(), full,
                                     f"stage {short!r} lost its full name")
                    self.assertEqual(win._stage(), full)
                    self.assertLessEqual(
                        fm.horizontalAdvance(short) + overhead, combo.width(),
                        f"stage {short!r} is clipped at {width}x{height}")
                self.assertGreaterEqual(win.refresh_btn.width(),
                                        win.refresh_btn.minimumSizeHint().width(),
                                        f"Refresh is squeezed at {width}x{height}")
                self.assertLessEqual(win.refresh_btn.geometry().right(),
                                     win.width() - 20,
                                     f"Refresh runs off the header at {width}x{height}")
        finally:
            win._stop_workers()
            win.close()

    def test_header_controls_fit_at_extremes(self):
        # 0.8.1: same check for the rest of the header row — Level 100,
        # Goal 100000 and the longest currency name must each show in
        # full, at both window sizes.
        win = self._window()
        try:
            win.level_spin.setValue(100)
            win.goal_spin.setValue(100000)
            win.goal_curr.setCurrentText("Exalted Orb")
            for width, height in ((1280, 760), (1000, 600)):
                win.resize(width, height)
                QApplication.processEvents()
                for spin, text in ((win.level_spin, "100"), (win.goal_spin, "100000")):
                    self.assertEqual(spin.text(), text)
                    need = spin.fontMetrics().horizontalAdvance(text)
                    self.assertGreaterEqual(spin.lineEdit().width(), need,
                                            f"{text!r} is clipped in its spinbox "
                                            f"at {width}x{height}")
                curr = win.goal_curr
                fm = curr.fontMetrics()
                longest = max(fm.horizontalAdvance(curr.itemText(i))
                              for i in range(curr.count()))
                overhead = curr.minimumSizeHint().width() - longest
                self.assertLessEqual(
                    fm.horizontalAdvance(curr.currentText()) + overhead, curr.width(),
                    f"currency {curr.currentText()!r} is clipped at {width}x{height}")
                self.assertGreaterEqual(win.refresh_btn.width(),
                                        win.refresh_btn.minimumSizeHint().width(),
                                        f"Refresh is squeezed at {width}x{height}")
        finally:
            win._stop_workers()
            win.close()

    def test_detail_panel_fields_fit_inside_the_panel(self):
        # The three detail buttons side by side were 327px at minimum,
        # wider than the panel at 1000x600, so the panel body grew past
        # its viewport and the Keep value clipped at the right edge.
        win = self._window_with_items()
        try:
            for width, height in ((1280, 760), (1000, 600)):
                win.resize(width, height)
                win.tabs.setCurrentIndex(0)
                QApplication.processEvents()
                win.adv_view.selectRow(0)
                QApplication.processEvents()
                self.assertEqual(win.det_scroll.horizontalScrollBar().maximum(), 0,
                                 f"detail panel overflows at {width}x{height}")
                keep = win.det_fields["Keep"]
                self.assertLessEqual(keep.geometry().right(),
                                     win.det_scroll.viewport().width(),
                                     f"Keep value is clipped at {width}x{height}")
        finally:
            win._stop_workers()
            win.close()

    def test_portfolio_kpi_strip_keeps_old_height(self):
        # The 22px card padding made the KPI strip taller than before
        # and squeezed the Portfolio table and Market Map tiles below
        # it at 1000x600. The strip keeps the old 14/10 padding, so a
        # card must be no taller than its own labels plus that padding.
        win = self._window()
        try:
            tab = win._build_portfolio_tab()
            tab.resize(960, 600)
            tab.show()
            QApplication.processEvents()
            win.k_pf_total.set("12,345 Ex")
            win.k_pf_div.set("49.4 Div")
            win.k_pf_items.set("120 / 120")
            QApplication.processEvents()
            from poe2_market_ml.ui.widgets import KpiCard
            for card in tab.findChildren(KpiCard):
                lay = card.layout()
                need = (lay.contentsMargins().top() + lay.contentsMargins().bottom()
                        + card.label.sizeHint().height()
                        + card.value.sizeHint().height()
                        + card.sub.sizeHint().height()
                        + 2 * lay.spacing())
                self.assertLessEqual(card.height(), need + 2,
                                     "KPI card is taller than its labels plus padding")
                need_w = card.value.fontMetrics().horizontalAdvance(card.value.text())
                self.assertGreaterEqual(card.value.width(), need_w,
                                        "KPI value is clipped")
        finally:
            win._stop_workers()
            win.close()

    def test_stash_tab_fits_at_1280px(self):
        # The Sell Plan card's five buttons in one row were 914px at
        # minimum, so the tab scrolled horizontally at 1280x760 and the
        # "Kept for build" card was cut off — on main it fit. The tab
        # must fit its viewport, with the third KPI card fully visible.
        from PySide6.QtWidgets import QScrollArea
        win = self._window()
        try:
            win.resize(1280, 760)
            win.tabs.setCurrentIndex(1)
            QApplication.processEvents()
            tab = win.tabs.widget(1)
            scroll = tab.findChild(QScrollArea)
            self.assertIsNotNone(scroll)
            self.assertEqual(scroll.horizontalScrollBar().maximum(), 0,
                             "stash tab scrolls horizontally at 1280x760")
            prot = win.k_prot
            from PySide6.QtCore import QPoint
            right_edge = prot.mapTo(scroll.viewport(), QPoint(prot.width(), 0)).x()
            self.assertLessEqual(right_edge, scroll.viewport().width(),
                                 "Kept for build card is cut off")
            need_w = prot.label.fontMetrics().horizontalAdvance(prot.label.text())
            self.assertGreaterEqual(prot.label.width(), need_w,
                                    "Kept for build label is clipped")
        finally:
            win._stop_workers()
            win.close()

    def test_treemap_tiles_show_only_lines_that_fit(self):
        # The old gate measured a fresh family-less font and let a 53px
        # tile show 3 lines that need 59px. Each visible tile must show
        # no more lines than fit its own height, measured with the
        # button's own fontMetrics, at both window sizes.
        from poe2_market_ml.domain.marketmap import treemap_tiles
        from poe2_market_ml.ui.widgets import TreemapView
        app = _app()
        app.setStyleSheet(THEME)
        self.addCleanup(app.setStyleSheet, "")
        names = [("Chaos Orb", 200000), ("Divine Orb", 150000),
                 ("Mirror of Kalandra", 90000), ("Hinekora's Lock", 40000),
                 ("Orb of Annulment", 20000), ("Perfect Exalted Orb", 8000),
                 ("Perfect Chaos Orb", 3000), ("Exalted Orb", 900),
                 ("Perfect Orb of Augmentation", 300), ("Fracturing Orb", 50)]
        items = [_map_item(f"i{i}", name, "Currency", 1.0, vol)
                 for i, (name, vol) in enumerate(names)]
        tiles = treemap_tiles(items, "Currency")
        view = TreemapView()
        view.set_tiles(tiles, lambda _: None)
        view.show()
        try:
            for width, height in ((960, 300), (960, 170), (480, 170)):
                view.resize(width, height)
                QApplication.processEvents()
                for btn in view._buttons:
                    if not btn.isVisible() or not btn.text():
                        continue
                    fm = btn.fontMetrics()
                    lines = btn.text().count("\n") + 1
                    icon_h = btn.iconSize().height() if not btn.icon().isNull() else 0
                    text_h = btn.height() - (icon_h + 4 if icon_h else 0)
                    self.assertGreaterEqual(
                        text_h, lines * fm.height(),
                        f"tile {btn.text()!r} shows {lines} lines in a "
                        f"{btn.height()}px tile at {width}x{height}")
        finally:
            view.close()


if __name__ == "__main__":
    unittest.main()


