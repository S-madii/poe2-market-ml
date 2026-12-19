"""Reusable Qt widgets: sortable table model, sparkline & badge delegates, price chart, theme."""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCharts import QChart, QChartView, QDateTimeAxis, QLineSeries, QValueAxis
from PySide6.QtCore import (QAbstractTableModel, QDateTime, QEvent, QMargins, QModelIndex, QObject, QPointF, QRectF,
                            QSortFilterProxyModel, Qt)
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QAbstractItemView, QFrame, QLabel, QStyle, QStyledItemDelegate, QVBoxLayout

SORT_ROLE = Qt.UserRole
SPARK_ROLE = Qt.UserRole + 1
OBJ_ROLE = Qt.UserRole + 2

GOLD = "#d4af37"
GREEN = "#5bd68a"
RED = "#e86f6f"
MUTED = "#8f98a8"

BADGE_COLORS = {
    "SELL NOW": ("#5a1f1f", "#ff9b9b"),
    "HOLD": ("#1f4a31", "#8ff0b5"),
    "FAST SELL": ("#4a3a12", "#f5d77f"),
    "STEADY": ("#24303f", "#a9c1dd"),
    "ILLIQUID": ("#2c2c2c", "#9a9a9a"),
    "High": ("#1f4a31", "#8ff0b5"),
    "Medium - check bench": ("#4a3a12", "#f5d77f"),
    "Low - EV estimate": ("#3d2a1a", "#f0b27f"),
    "Suspicious - verify recipe in-game": ("#5a1f1f", "#ff9b9b"),
    "TRIGGERED": ("#5a1f1f", "#ff9b9b"),
    "WATCHING": ("#24303f", "#a9c1dd"),
    "OFF": ("#2c2c2c", "#9a9a9a"),
    "STRONG DIP": ("#154d2b", "#7bf5a8"),
    "DIP": ("#1f4a31", "#8ff0b5"),
    "FAIR": ("#24303f", "#a9c1dd"),
    "HIGH": ("#5a1f1f", "#ff9b9b"),
}

_ASSETS = (Path(__file__).resolve().parent / "assets").as_posix()

THEME = f"""
* {{ font-family: "Inter", "Segoe UI", "SF Pro Text", "Helvetica Neue", "Noto Sans", "Cantarell", "Ubuntu", sans-serif;
     font-size: 13px; }}
QMainWindow, QWidget {{ background-color: #0e1014; color: #e6dfd3; }}
QLabel, QCheckBox {{ background: transparent; }}
QWidget#Transparent {{ background: transparent; }}
QFrame#Card {{ background-color: #161920; border: 1px solid #262b36; border-radius: 10px; }}
QFrame#HeaderBar {{ background-color: #12151b; border: 1px solid #262b36; border-radius: 10px; }}
QLabel#Title {{ color: {GOLD}; font-size: 19px; font-weight: 800; }}
QLabel#Subtle {{ color: {MUTED}; }}
QLabel#CardLabel {{ color: {MUTED}; font-size: 11px; font-weight: 600; letter-spacing: 0.5px; }}
QLabel#CardValue {{ color: #f3e6c8; font-size: 16px; font-weight: 700; }}
QLabel#Section {{ color: {GOLD}; font-size: 14px; font-weight: 700; }}
QLabel#Big {{ color: #f8e5b5; font-size: 26px; font-weight: 800; }}
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {{
    background-color: #1a1e27; border: 1px solid #333a48; border-radius: 6px; padding: 5px 8px; color: #f2ece1;
    selection-background-color: #6b5418;
}}
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QLineEdit:hover {{ border: 1px solid #4a5263; }}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {{ border: 1px solid {GOLD}; }}
QSpinBox, QDoubleSpinBox {{ padding-right: 20px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border; width: 18px; border: none; border-left: 1px solid #333a48; background: #20252f;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: 6px; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 6px; }}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{ background: #2c3340; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url({_ASSETS}/chevron-up-muted.svg); width: 9px; height: 7px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url({_ASSETS}/chevron-down-muted.svg); width: 9px; height: 7px; }}
QSpinBox::up-arrow:hover, QDoubleSpinBox::up-arrow:hover {{ image: url({_ASSETS}/chevron-up-gold.svg); }}
QSpinBox::down-arrow:hover, QDoubleSpinBox::down-arrow:hover {{ image: url({_ASSETS}/chevron-down-gold.svg); }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url({_ASSETS}/chevron-down-muted.svg); width: 10px; height: 8px; }}
QComboBox::down-arrow:on, QComboBox::down-arrow:hover {{ image: url({_ASSETS}/chevron-down-gold.svg); }}
QComboBox QAbstractItemView {{
    background-color: #1a1e27; border: 1px solid #333a48; selection-background-color: #3a2f12; outline: 0;
}}
QPushButton {{
    background-color: #a17c2a; color: #0e1014; font-weight: 700; border: none; border-radius: 6px; padding: 7px 14px;
}}
QPushButton:hover {{ background-color: #c9a043; }}
QPushButton:pressed {{ background-color: #8a6a22; }}
QPushButton:disabled {{ background-color: #3d3a33; color: #807a6e; }}
QPushButton:focus {{ outline: none; }}
QPushButton#Ghost {{ background-color: #1d222c; color: #e6dfd3; border: 1px solid #333a48; }}
QPushButton#Ghost:hover {{ border: 1px solid {GOLD}; color: {GOLD}; }}
QPushButton#Ghost:disabled {{ background-color: #181b22; color: #5d6472; border: 1px solid #262b36; }}
QPushButton#Danger {{ background-color: #3a1d1d; color: #ff9b9b; }}
QPushButton#Danger:hover {{ background-color: #5a2626; }}
QTabWidget::pane {{ border: 1px solid #262b36; border-radius: 10px; top: -1px; background: #12151b; }}
QTabBar::tab {{
    background: #161920; color: {MUTED}; padding: 9px 18px; border: 1px solid #262b36; border-bottom: none;
    border-top-left-radius: 8px; border-top-right-radius: 8px; margin-right: 3px; font-weight: 600;
}}
QTabBar::tab:selected {{ background: #12151b; color: {GOLD}; }}
QTabBar::tab:hover {{ color: #f3e6c8; }}
QTableView {{
    background-color: #12151b; alternate-background-color: #161a21; gridline-color: transparent;
    border: 1px solid #262b36; border-radius: 8px; selection-background-color: #33290f; selection-color: #fbe9bd;
}}
QTableView::item {{ padding: 4px; }}
QTableView::item:hover {{ background-color: #1c212b; }}
QTableView::item:selected {{ background-color: #33290f; color: #fbe9bd; }}
QTableView QTableCornerButton::section {{ background-color: #191d25; border: none; }}
QHeaderView::section {{
    background-color: #191d25; color: {GOLD}; font-weight: 700; padding: 7px 6px; border: none;
    border-bottom: 1px solid #2f3542;
}}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #333a48; border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:horizontal {{ background: #333a48; border-radius: 3px; min-width: 30px; }}
QScrollBar::handle:hover {{ background: #4a5263; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid #444c5c; border-radius: 4px; background: #1a1e27; }}
QCheckBox::indicator:hover {{ border: 1px solid {GOLD}; }}
QCheckBox::indicator:checked {{ background: {GOLD}; border: 1px solid {GOLD}; }}
QStatusBar {{ color: {MUTED}; }}
QToolTip {{ background-color: #1d222c; color: #f3e6c8; border: 1px solid {GOLD}; padding: 6px; }}
QSplitter::handle {{ background: #12151b; width: 6px; }}
QSplitter::handle:hover {{ background: #262b36; }}
"""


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
        f.setPointSizeF(max(7.5, f.pointSizeF() - 1.5))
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
                f.setPointSizeF(f.pointSizeF() + 0.5)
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
        self.label = QLabel(label)
        self.label.setObjectName("CardLabel")
        self.value = QLabel(value)
        self.value.setObjectName("CardValue")
        self.value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.label)
        lay.addWidget(self.value)

    def set(self, value: str, tooltip: str = "", color: str | None = None) -> None:
        self.value.setText(value)
        self.setToolTip(tooltip)
        self.value.setStyleSheet(f"color: {color};" if color else "")


# ------------------------------------------------------------------------- chart
class PriceChart(QChartView):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setRenderHint(QPainter.Antialiasing)
        self.setMinimumHeight(220)
        self.setStyleSheet("background: transparent;")
        self.show_empty("Select an item")

    def _base_chart(self, title: str) -> QChart:
        ch = QChart()
        ch.setTheme(QChart.ChartThemeDark)
        ch.setBackgroundBrush(QBrush(QColor("#161920")))
        ch.setBackgroundRoundness(8)
        ch.setTitle(title)
        ch.setTitleBrush(QBrush(QColor(GOLD)))
        tf = QFont(self.font())
        tf.setBold(True)
        ch.setTitleFont(tf)
        ch.legend().setFont(self._small_font())
        ch.legend().setLabelColor(QColor("#c9c2b5"))
        ch.legend().setAlignment(Qt.AlignBottom)
        ch.setMargins(QMargins(4, 4, 4, 4))
        return ch

    def _small_font(self) -> QFont:
        f = QFont(self.font())
        f.setPointSizeF(max(7.5, f.pointSizeF() - 1.0))
        return f

    def show_empty(self, msg: str) -> None:
        ch = self._base_chart(msg)
        ch.legend().hide()
        self.setChart(ch)

    def show_item(self, name: str, current_ex: float, sparkline: list[float], history: list[tuple[int, float]]) -> None:
        ch = self._base_chart(f"{name} — price in Exalts")
        now_ms = int(time.time() * 1000)
        all_vals: list[float] = []
        all_ts: list[int] = []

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
            h.setPen(QPen(QColor("#6fb7ff"), 1.8))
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
        ax.setGridLineColor(QColor("#232833"))
        ax.setRange(QDateTime.fromMSecsSinceEpoch(min(all_ts)), QDateTime.fromMSecsSinceEpoch(max(all_ts)))
        ay = QValueAxis()
        lo, hi = min(all_vals), max(all_vals)
        pad = (hi - lo) * 0.12 or max(0.05, hi * 0.1)
        ay.setRange(max(0.0, lo - pad), hi + pad)
        ay.setLabelFormat("%.2f")
        ay.setLabelsColor(QColor(MUTED))
        ay.setLabelsFont(self._small_font())
        ay.setGridLineColor(QColor("#232833"))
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
    return "" if v is None else f"{float(v):+.1f}%"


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
