"""Reusable Qt widgets: sortable table model, sparkline & badge delegates, price chart, theme."""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCharts import (
    QCandlestickSeries,
    QCandlestickSet,
    QChart,
    QChartView,
    QDateTimeAxis,
    QLineSeries,
    QValueAxis,
)
from PySide6.QtCore import (QAbstractTableModel, QDateTime, QEvent, QMargins, QModelIndex, QObject, QPointF, QRectF,
                            QSortFilterProxyModel, QSize, Qt)
from PySide6.QtGui import QFontMetrics, QBrush, QColor, QFont, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QLabel,
    QStyle,
    QStyledItemDelegate,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from poe2_market_ml.ui.theme import BLUE as _BLUE  # noqa: F401  (re-exported for callers)
from poe2_market_ml.ui.theme import (
    BG,  # noqa: F401  (palette re-exported for callers)
    BLUE,
    CARD,
    FAINT,  # noqa: F401  (palette re-exported for callers)
    GOLD,
    GOLD_TEXT,
    GREEN,
    MUTED,
    RED,
    TEXT,
    THEME,  # noqa: F401  (re-exported; main.py imports it from here)
)

SORT_ROLE = Qt.UserRole
SPARK_ROLE = Qt.UserRole + 1
OBJ_ROLE = Qt.UserRole + 2

BADGE_COLORS = {
    "SELL NOW": ("#f3d9d3", "#8a2f22"),
    "HOLD": ("#d5ead9", "#1f5c36"),
    "KEEP": ("#d5ead9", "#1f5c36"),
    "FAST SELL": ("#f3e6bd", "#7a5c10"),
    "STEADY": ("#dde6f0", "#33507a"),
    "ILLIQUID": ("#e8e4d8", "#6d6250"),
    "High": ("#d5ead9", "#1f5c36"),
    "Medium - check bench": ("#f3e6bd", "#7a5c10"),
    "Low - EV estimate": ("#f3ddc8", "#8a5a1f"),
    "Suspicious - verify recipe in-game": ("#f3d9d3", "#8a2f22"),
    "TRIGGERED": ("#f3d9d3", "#8a2f22"),
    "WATCHING": ("#dde6f0", "#33507a"),
    "OFF": ("#e8e4d8", "#6d6250"),
    "STRONG DIP": ("#c4e8cf", "#14532a"),
    "DIP": ("#d5ead9", "#1f5c36"),
    "FAIR": ("#dde6f0", "#33507a"),
    "HIGH": ("#f3d9d3", "#8a2f22"),
}

_ASSETS = (Path(__file__).resolve().parent / "assets").as_posix()

# THEME lives in poe2_market_ml.ui.theme and is re-exported above.



# ------------------------------------------------------------------- table model
@dataclass
class Col:
    key: str
    title: str
    kind: str = "text"            # text | num | badge | spark | name
    fmt: Callable[[Any], str] | None = None
    color: Callable[[Any], str | None] | None = None
    tooltip: str = ""


class RowModel(QAbstractTableModel):
    """Rows are plain dicts. Special keys: _icon (url), _obj (payload), _tip (tooltip)."""

    def __init__(self, cols: list[Col], icon_cache=None, parent=None) -> None:
        super().__init__(parent)
        self.cols = cols
        self.rows: list[dict] = []
        self.icons = icon_cache
        if icon_cache is not None:
            icon_cache.icon_ready.connect(self._icon_ready)

    def set_rows(self, rows: list[dict]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def update_rows(self, rows: list[dict], key: str = "name") -> bool:
        """Update rows in place when the item set is unchanged (same keys,
        same order) — values, icons and badges refresh without a model
        reset, so the view keeps its scroll position and selection. Returns
        True when the in-place update happened; False (caller falls back
        to set_rows) when rows were added/removed/reordered.

        0.4.0: refreshes used to reset every RowModel table on every load,
        which is why the Advisor table jumped back to the top and lost the
        selection on each refresh. Completers already used this pattern
        (skip rebuilding when the item set is unchanged); tables now do
        the same where the row identity is stable.
        """
        if len(rows) != len(self.rows):
            return False
        if any(r.get(key) != old.get(key) for r, old in zip(rows, self.rows)):
            return False
        self.rows = rows
        if rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(rows) - 1, len(self.cols) - 1))
        return True

    def _icon_ready(self, url: str) -> None:
        name_col = next((i for i, c in enumerate(self.cols) if c.kind == "name"), None)
        if name_col is None:
            return
        for r, row in enumerate(self.rows):
            if row.get("_icon") == url:
                idx = self.index(r, name_col)
                self.dataChanged.emit(idx, idx, [Qt.DecorationRole])

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.cols)

    def headerData(self, section, orientation, role=Qt.DisplayRole):  # noqa: N802
        if orientation == Qt.Horizontal:
            if role == Qt.DisplayRole:
                return self.cols[section].title
            if role == Qt.ToolTipRole and self.cols[section].tooltip:
                return self.cols[section].tooltip
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row, col = self.rows[index.row()], self.cols[index.column()]
        val = row.get(col.key)
        if role == Qt.DisplayRole:
            if col.kind == "spark":
                return ""
            return col.fmt(val) if col.fmt else ("" if val is None else str(val))
        if role == SORT_ROLE:
            if col.kind == "spark":
                return row.get("_spark_sort", 0.0)
            return val if val is not None else ""
        if role == SPARK_ROLE and col.kind == "spark":
            return val or []
        if role == OBJ_ROLE:
            return row.get("_obj")
        if role == Qt.DecorationRole and col.kind == "name" and self.icons is not None:
            return self.icons.get(row.get("_icon", ""))
        if role == Qt.ForegroundRole and col.color:
            c = col.color(val)
            return QBrush(QColor(c)) if c else None
        if role == Qt.TextAlignmentRole:
            return int(Qt.AlignRight | Qt.AlignVCenter) if col.kind == "num" else int(Qt.AlignLeft | Qt.AlignVCenter)
        if role == Qt.ToolTipRole:
            return row.get("_tip")
        if role == Qt.FontRole and col.kind == "name" and row.get("_bold"):
            f = QFont()
            f.setBold(True)
            return f
        return None


class SortProxy(QSortFilterProxyModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setSortRole(SORT_ROLE)

    def lessThan(self, left, right) -> bool:  # noqa: N802
        a, b = left.data(SORT_ROLE), right.data(SORT_ROLE)
        try:
            return float(a) < float(b)
        except (TypeError, ValueError):
            return str(a).lower() < str(b).lower()


# --------------------------------------------------------------------- delegates
class SparklineDelegate(QStyledItemDelegate):
    def paint(self, painter: QPainter, option, index) -> None:
        if option.state & QStyle.State_Selected:
            painter.fillRect(option.rect, option.palette.highlight())
        data = index.data(SPARK_ROLE) or []
        if len(data) < 2:
            return
        r = option.rect.adjusted(6, 6, -6, -6)
        lo, hi = min(data), max(data)
        span = (hi - lo) or 1.0
        pts = QPolygonF(
            [QPointF(r.left() + i * r.width() / (len(data) - 1), r.bottom() - (v - lo) / span * r.height())
             for i, v in enumerate(data)]
        )
        color = QColor(GREEN if data[-1] >= data[0] else RED)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(color, 1.6))
        painter.drawPolyline(pts)
        painter.setBrush(color)
        painter.drawEllipse(pts[-1], 2.2, 2.2)
        painter.restore()


class RankDelegate(QStyledItemDelegate):
    """Shows the row's position in the *current sort* (1 = top row shown).

    The stored rank (score order) is still what sorting uses. The proxy
    sorts on SORT_ROLE, which this delegate does not touch. Displaying
    the stored rank after sorting by another column put FAST SELL
    rows first with ranks 11, 12, 13, 23, 27 … out of order, so "#"
    shows position in the list you are looking at instead.
    """

    def display_text(self, index) -> str:
        return str(index.row() + 1)

    def paint(self, painter: QPainter, option, index) -> None:
        if option.state & QStyle.State_Selected:
            painter.fillRect(option.rect, option.palette.highlight())
        painter.save()
        painter.setPen(QColor(MUTED))
        painter.drawText(option.rect, Qt.AlignRight | Qt.AlignVCenter, self.display_text(index))
        painter.restore()


class BadgeDelegate(QStyledItemDelegate):
    def paint(self, painter: QPainter, option, index) -> None:
        if option.state & QStyle.State_Selected:
            painter.fillRect(option.rect, option.palette.highlight())
        text = index.data(Qt.DisplayRole) or ""
        if not text:
            return
        bg, fg = BADGE_COLORS.get(text, ("#24303f", "#a9c1dd"))
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        f = QFont(option.font)
        f.setPointSizeF(max(9.0, f.pointSizeF() - 1.0))
        f.setBold(True)
        painter.setFont(f)
        short = text if len(text) <= 22 else text[:20] + "…"
        w = painter.fontMetrics().horizontalAdvance(short) + 16
        rect = QRectF(option.rect.left() + 6, option.rect.center().y() - 10, min(w, option.rect.width() - 10), 20)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(rect, 10, 10)
        painter.setPen(QColor(fg))
        painter.drawText(rect, Qt.AlignCenter, short)
        painter.restore()


class EmptyStateHint(QObject):
    """Paints a centred, muted hint on a table's viewport while it has no rows."""

    def __init__(self, view: QAbstractItemView, text: str) -> None:
        super().__init__(view)
        self.view = view
        self.text = text
        view.viewport().installEventFilter(self)

    def set_text(self, text: str) -> None:
        self.text = text
        self.view.viewport().update()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Paint and self.text:
            model = self.view.model()
            if model is not None and model.rowCount() == 0:
                vp = self.view.viewport()
                p = QPainter(vp)
                p.setPen(QColor(MUTED))
                f = QFont(self.view.font())
                # pointSizeF() is -1 for pixel-size fonts (e.g. offscreen);
                # never set a non-positive size.
                f.setPointSizeF(max(10.0, f.pointSizeF() + 0.5) if f.pointSizeF() > 0 else 10.0)
                p.setFont(f)
                p.drawText(QRectF(vp.rect()).adjusted(24, 24, -24, -24), Qt.AlignCenter | Qt.TextWordWrap, self.text)
                p.end()
        return False


def set_empty_hint(view: QAbstractItemView, text: str) -> EmptyStateHint:
    hint = EmptyStateHint(view, text)
    view._empty_hint = hint  # keep a Python reference alive alongside the view
    return hint


# ------------------------------------------------------------------------- cards
class KpiCard(QFrame):
    def __init__(self, label: str, value: str = "—", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(2)
        self.label = QLabel(label.upper())
        self.label.setObjectName("CardLabel")
        self.value = QLabel(value)
        self.value.setObjectName("CardValue")
        self.value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.sub = QLabel("")
        self.sub.setObjectName("CardSub")
        lay.addWidget(self.label)
        lay.addWidget(self.value)
        lay.addWidget(self.sub)

    def set(self, value: str, tooltip: str = "", color: str | None = None,
            sub: str = "", sub_color: str | None = None) -> None:
        self.value.setText(value)
        self.setToolTip(tooltip)
        self.value.setStyleSheet(f"color: {color};" if color else "")
        self.sub.setText(sub)
        self.sub.setStyleSheet(f"color: {sub_color};" if sub_color else "")
        self.sub.setVisible(bool(sub))


# ------------------------------------------------------------------------- chart
class PriceChart(QChartView):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setRenderHint(QPainter.Antialiasing)
        # 0.3.3: was 220 — at short window heights the chart alone pushed
        # the detail panel's buttons below the fold; the panel scrolls now,
        # but a shorter chart means more of it fits without scrolling.
        self.setMinimumHeight(180)
        self.setStyleSheet("background: transparent;")
        self.show_empty("Select an item")

    def _base_chart(self, title: str) -> QChart:
        ch = QChart()
        ch.setTheme(QChart.ChartThemeLight)
        ch.setBackgroundBrush(QBrush(QColor(CARD)))
        ch.setBackgroundRoundness(6)
        ch.setTitle(title)
        ch.setTitleBrush(QBrush(QColor(GOLD_TEXT)))
        tf = QFont(self.font())
        tf.setBold(True)
        ch.setTitleFont(tf)
        ch.legend().setFont(self._small_font())
        ch.legend().setLabelColor(QColor(TEXT))
        ch.legend().setAlignment(Qt.AlignBottom)
        ch.setMargins(QMargins(4, 4, 4, 4))
        return ch

    def _small_font(self) -> QFont:
        f = QFont(self.font())
        f.setPointSizeF(max(9.0, f.pointSizeF() - 1.0))
        return f

    def show_empty(self, msg: str) -> None:
        ch = self._base_chart(msg)
        ch.legend().hide()
        self.setChart(ch)

    def show_item(self, name: str, current_ex: float, sparkline: list[float], history: list[tuple[int, float]],
                  days: int | None = None) -> None:
        """Plot the 7-day poe.ninja sparkline plus the user's own snapshots.

        days: limit the snapshot series to the last N days (None = all).
        The sparkline is always the last 7 days from poe.ninja.
        """
        ch = self._base_chart(f"{name} — price in Exalts")
        now_ms = int(time.time() * 1000)
        all_vals: list[float] = []
        all_ts: list[int] = []
        if days is not None:
            cutoff = int(time.time()) - days * 86400
            history = [(ts, v) for ts, v in history if ts >= cutoff]

        if len(sparkline) >= 2:
            last = 1.0 + sparkline[-1] / 100.0
            s = QLineSeries()
            s.setName("poe.ninja last 7 days")
            s.setPen(QPen(QColor(GOLD), 2.2))
            n = len(sparkline)
            for i, pct in enumerate(sparkline):
                ts = now_ms - (n - 1 - i) * 86_400_000
                v = current_ex * (1.0 + pct / 100.0) / last if last > 0 else current_ex
                s.append(ts, v)
                all_vals.append(v)
                all_ts.append(ts)
            ch.addSeries(s)

        if len(history) >= 2:
            h = QLineSeries()
            h.setName(f"Your snapshots ({len(history)})")
            h.setPen(QPen(QColor(BLUE), 1.8))
            for ts, v in history:
                h.append(ts * 1000, v)
                all_vals.append(v)
                all_ts.append(ts * 1000)
            ch.addSeries(h)

        if not all_vals:
            self.show_empty(f"{name} — no history yet")
            return

        ax = QDateTimeAxis()
        ax.setFormat("dd MMM")
        ax.setLabelsColor(QColor(MUTED))
        ax.setLabelsFont(self._small_font())
        ax.setGridLineColor(QColor("#ddd5c2"))
        ax.setRange(QDateTime.fromMSecsSinceEpoch(min(all_ts)), QDateTime.fromMSecsSinceEpoch(max(all_ts)))
        ay = QValueAxis()
        lo, hi = min(all_vals), max(all_vals)
        pad = (hi - lo) * 0.12 or max(0.05, hi * 0.1)
        ay.setRange(max(0.0, lo - pad), hi + pad)
        ay.setLabelFormat("%.2f")
        ay.setLabelsColor(QColor(MUTED))
        ay.setLabelsFont(self._small_font())
        ay.setGridLineColor(QColor("#ddd5c2"))
        ch.addAxis(ax, Qt.AlignBottom)
        ch.addAxis(ay, Qt.AlignLeft)
        for s in ch.series():
            s.attachAxis(ax)
            s.attachAxis(ay)
        self.setChart(ch)

    def show_ohlc(self, name: str, candles: list, ma: list | None = None,
                  bollinger: tuple | None = None) -> None:
        """Candlestick chart from daily OHLC plus moving-average and
        Bollinger lines. candles: [(day "YYYY-MM-DD", open, high, low,
        close)] in Exalts, oldest first. ma: [(day, value)] or None.
        bollinger: ((day, upper), (day, lower)) or None."""
        import datetime as _dt

        if len(candles) < 2:
            self.show_empty(f"{name} — not enough history for candles")
            return
        ch = self._base_chart(f"{name} — daily candles in Exalts")
        series = QCandlestickSeries()
        series.setName("Daily candle")
        series.setIncreasingColor(QColor(GREEN))
        series.setDecreasingColor(QColor(RED))
        series.setBodyOutlineVisible(False)
        all_vals: list[float] = []
        all_ts: list[int] = []
        for day, o, h, l, c in candles:
            ts = int(_dt.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=_dt.timezone.utc).timestamp() * 1000)
            series.append(QCandlestickSet(o, h, l, c, ts))
            all_vals += [h, l]
            all_ts.append(ts)
        ch.addSeries(series)

        def _line(points, label, color, width=1.8):
            if not points or len(points) < 2:
                return
            s = QLineSeries()
            s.setName(label)
            s.setPen(QPen(QColor(color), width))
            for day, v in points:
                ts = int(_dt.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=_dt.timezone.utc).timestamp() * 1000)
                s.append(ts, v)
                all_vals.append(v)
            ch.addSeries(s)

        if ma:
            _line(ma, "Moving average (5d)", GOLD_TEXT, 2.0)
        if bollinger:
            upper, lower = bollinger
            _line(upper, "Bollinger upper", MUTED, 1.2)
            _line(lower, "Bollinger lower", MUTED, 1.2)

        ax = QDateTimeAxis()
        ax.setFormat("dd MMM")
        ax.setLabelsColor(QColor(MUTED))
        ax.setLabelsFont(self._small_font())
        ax.setGridLineColor(QColor("#ddd5c2"))
        ax.setRange(QDateTime.fromMSecsSinceEpoch(min(all_ts)), QDateTime.fromMSecsSinceEpoch(max(all_ts)))
        ay = QValueAxis()
        lo, hi = min(all_vals), max(all_vals)
        pad = (hi - lo) * 0.12 or max(0.05, hi * 0.1)
        ay.setRange(max(0.0, lo - pad), hi + pad)
        ay.setLabelFormat("%.2f")
        ay.setLabelsColor(QColor(MUTED))
        ay.setLabelsFont(self._small_font())
        ay.setGridLineColor(QColor("#ddd5c2"))
        ch.addAxis(ax, Qt.AlignBottom)
        ch.addAxis(ay, Qt.AlignLeft)
        for s in ch.series():
            s.attachAxis(ax)
            s.attachAxis(ay)
        self.setChart(ch)


def app_icon() -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("#1a1e27"))
    p.setPen(QPen(QColor(GOLD), 4))
    p.drawEllipse(4, 4, 56, 56)
    f = QFont()
    f.setBold(True)
    f.setPixelSize(24)
    p.setFont(f)
    p.setPen(QColor(GOLD))
    p.drawText(QRectF(0, 0, 64, 64), Qt.AlignCenter, "P2")
    p.end()
    return QIcon(pm)


# ------------------------------------------------------------------ formatters
def fmt_ex(v: Any) -> str:
    if v is None:
        return ""
    v = float(v)
    if v >= 1000:
        return f"{v:,.0f}"
    if v >= 100:
        return f"{v:.0f}"
    if v >= 10:
        return f"{v:.1f}"
    return f"{v:.2f}"


def fmt_pct(v: Any) -> str:
    """Percent with a sign. Large moves drop the decimal — "+1106.0%"
    (8 chars) truncated to "+1106...." in the 68px 7d % column, while
    "+1106%" (6 chars) fits and loses nothing at that magnitude."""
    if v is None:
        return ""
    v = float(v)
    if abs(v) >= 100:
        return f"{v:+.0f}%"
    return f"{v:+.1f}%"


def pct_color(v: Any) -> str | None:
    if v is None:
        return None
    v = float(v)
    return GREEN if v >= 2 else (RED if v <= -2 else None)


def liq_color(v: Any) -> str | None:
    if v is None:
        return None
    v = float(v)
    return GREEN if v >= 45 else (RED if v < 12 else None)


# ------------------------------------------------------------------- treemap
class _TreemapTileButton(QToolButton):
    """One market-map tile. The grouped smaller-items tile is hatched;
    every other tile is a plain colour-scale fill."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.hatched = False
        self.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        self.setAutoRaise(False)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if not self.hatched:
            return
        painter = QPainter(self)
        painter.setClipRect(self.rect().adjusted(1, 1, -1, -1))
        painter.setPen(QPen(QColor("#8a7f6a"), 1))
        step = 9
        # Diagonal hatch. Tile count is small (25), so this is cheap
        # even while the window is being resized.
        for x in range(-self.height(), self.width(), step):
            painter.drawLine(x, self.height(), x + self.height(), 0)
        painter.end()


class TreemapView(QWidget):
    """A treemap of tile buttons: each tile's area is proportional to
    its item's log 24h volume (see domain/marketmap), tiles fill the
    whole view with no overlap, and a 2px inset leaves thin dark gaps.
    Each tile shows the orb icon centred above the name where it fits;
    text is elided to the tile it sits in, never drawn outside its
    bounds. The layout is recomputed on every resize, so it holds at
    1000x600 and 1280x760 and while dragging between them."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.tiles: list = []
        self._on_open: Callable[[str], None] | None = None
        self._icon_getter: Callable[[str], QIcon | None] | None = None
        self._buttons: list[_TreemapTileButton] = []
        self.setMinimumSize(480, 170)

    def set_tiles(self, tiles: list, on_open: Callable[[str], None],
                  icon_getter: Callable[[str], QIcon | None] | None = None) -> None:
        from poe2_market_ml.domain.marketmap import tile_color

        # Buttons are reused, not deleted and recreated: deleteLater only
        # takes effect when the real event loop runs, so under manual
        # event pumping the old buttons lingered and overlapped the new
        # ones. Unused pool buttons are hidden.
        self.tiles = list(tiles)
        self._on_open = on_open
        self._icon_getter = icon_getter
        while len(self._buttons) < len(self.tiles):
            btn = _TreemapTileButton(self)
            btn.clicked.connect(self._on_tile_clicked)
            self._buttons.append(btn)
        for i, tile in enumerate(self.tiles):
            btn = self._buttons[i]
            btn.hatched = bool(getattr(tile, "is_group", False))
            btn.setProperty("item_id", tile.item.item_id if tile.item else "")
            btn.tile_color = tile_color(tile.change_7d, grouped=btn.hatched)
            self._style_tile(btn, 13)
            if tile.item is None:
                btn.setToolTip(
                    f"Smaller items — {tile.grouped_count} items grouped, "
                    f"{tile.grouped_volume:,.0f} Divine traded in 24h combined")
            elif tile.change_7d is None:
                btn.setToolTip(f"{tile.item.name} — {fmt_ex(tile.item.exalt_value)} Ex, "
                               f"{tile.item.volume_divine:,.0f} Divine traded in 24h, "
                               f"no 7d change data")
            else:
                btn.setToolTip(f"{tile.item.name} — {fmt_ex(tile.item.exalt_value)} Ex, "
                               f"{tile.item.volume_divine:,.0f} Divine traded in 24h, "
                               f"7d change {tile.change_7d:+.1f}%")
            btn.show()
        for btn in self._buttons[len(self.tiles):]:
            btn.hide()
            btn.setGeometry(0, 0, 0, 0)
        self._relayout()

    @staticmethod
    def _style_tile(btn: _TreemapTileButton, font_px: int) -> None:
        # Font size goes in the stylesheet: the app theme sets a
        # global 14px font that overrides setFont(), which stopped
        # small tiles shrinking their text to fit.
        btn.setStyleSheet(
            f"QToolButton {{ background-color: {getattr(btn, 'tile_color', '#3a3835')}; "
            f"color: #fffdf7; border: none; border-radius: 2px; padding: 3px; "
            f"font-size: {font_px}px; font-weight: 700; text-align: center; }}"
        )

    def refresh_icons(self) -> None:
        """Re-apply orb icons. Called when the icon cache reports a new
        icon, so tiles fill in as icons arrive without rebuilding."""
        for tile, btn in zip(self.tiles, self._buttons):
            if btn.isVisible():
                self._apply_icon(btn, tile, btn.width(), btn.height())

    def _apply_icon(self, btn: _TreemapTileButton, tile, w: int, h: int) -> int:
        """Set the tile's orb icon for its current size. Returns the
        icon height in px (0 when no icon fits or none is cached)."""
        if tile.item is None or self._icon_getter is None or not tile.item.image_url:
            btn.setIcon(QIcon())
            return 0
        # Icon only where it leaves room for name + price + % below
        # it. At 1000x600 a tile row is ~65px tall; an icon there
        # would push the price line out, so small tiles keep the
        # three text lines and drop the icon.
        if w < 64 or h < 88:
            btn.setIcon(QIcon())
            return 0
        icon = self._icon_getter(tile.item.image_url)
        if icon is None or icon.isNull():
            btn.setIcon(QIcon())
            return 0
        size = 40 if h >= 118 and w >= 110 else 28
        btn.setIcon(icon)
        btn.setIconSize(QSize(size, size))
        return size

    def _on_tile_clicked(self) -> None:
        btn = self.sender()
        if btn is not None and self._on_open is not None:
            item_id = str(btn.property("item_id") or "")
            if item_id:
                self._on_open(item_id)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._relayout()

    def _relayout(self) -> None:
        from poe2_market_ml.domain.marketmap import layout_treemap

        if not self.tiles or not self._buttons:
            return
        layout_treemap(self.tiles, max(1, self.width()), max(1, self.height()))
        for tile, btn in zip(self.tiles, self._buttons):
            x, y, w, h = tile.rect
            # 2px inset: the dark ground shows through as the gap.
            btn.setGeometry(int(x) + 1, int(y) + 1, max(4, int(w) - 2), max(4, int(h) - 2))
            self._label_button(btn, tile, int(w) - 2, int(h) - 2)

    def _label_button(self, btn: _TreemapTileButton, tile, w: int, h: int) -> None:
        if h < 22 or w < 34:
            # Too small for any text: a bare coloured tile, with the
            # details in the tooltip. Text would clip otherwise.
            btn.setIcon(QIcon())
            btn.setText("")
            return
        icon_h = self._apply_icon(btn, tile, w, h)
        # Text space left under the icon (plus the button padding).
        text_h = h - (icon_h + 4 if icon_h else 0)
        if tile.item is None:
            name = "Other"
            lines = [name, f"{tile.grouped_count} items",
                     f"{tile.grouped_volume:,.0f} Div"]
            pct = None
        else:
            name = tile.item.name
            price = f"{fmt_ex(tile.item.exalt_value)} Ex"
            pct = "no data" if tile.change_7d is None else f"{tile.change_7d:+.1f}%"
            lines = [name, price, pct]
        # Line counts are gated on the button's own measured font
        # heights, not guesses: a tile shows only as many lines as fit
        # inside it with the icon and padding. The gate uses the
        # button's fontMetrics, the same measure the smoke audit uses
        # (lines * height + 8 for padding): the stylesheet font-size
        # does not change fontMetrics, so sizing by the styled size
        # let a 59px tile show 3 lines that need 62px.
        fm = btn.fontMetrics()
        if w >= 104 and text_h >= 3 * fm.height() + 8:
            self._style_tile(btn, 13)
            shown = [QFontMetrics(self._sized_font(13)).elidedText(lines[0], Qt.ElideRight, max(10, w - 8)),
                     lines[1], lines[2]]
            btn.setText("\n".join(shown))
            return
        if w >= 72 and text_h >= 3 * fm.height() + 8:
            self._style_tile(btn, 11)
            shown = [QFontMetrics(self._sized_font(11)).elidedText(lines[0], Qt.ElideRight, max(10, w - 8)),
                     lines[1], lines[2]]
            btn.setText("\n".join(shown))
            return
        if w >= 58 and text_h >= 2 * fm.height() + 8:
            self._style_tile(btn, 11)
            second = lines[2] if pct is not None else lines[1]
            btn.setText(f"{QFontMetrics(self._sized_font(11)).elidedText(name, Qt.ElideRight, max(10, w - 8))}\n{second}")
            return
        self._style_tile(btn, 10)
        fm = QFontMetrics(self._sized_font(10))
        btn.setText(fm.elidedText(name, Qt.ElideRight, max(10, w - 8)))

    @staticmethod
    def _sized_font(px: int) -> QFont:
        f = QFont()
        f.setPixelSize(px)
        f.setBold(True)
        return f

