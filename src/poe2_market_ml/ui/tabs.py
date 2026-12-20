"""Shared tab-building helpers (moved out of main.py in 0.3.0).

Small factories for the card / section / button / table-view pieces every
tab uses, so main.py holds the window logic and these hold the repetition.
"""
from __future__ import annotations

import shutil
import subprocess

from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableView,
    QVBoxLayout,
)

from poe2_market_ml.ui.widgets import (
    BadgeDelegate,
    RankDelegate,
    RowModel,
    SortProxy,
    SparklineDelegate,
    set_empty_hint,
)


def card(parent_layout=None, margins=(16, 14, 16, 14)) -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("Card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(*margins)
    lay.setSpacing(10)
    if parent_layout is not None:
        parent_layout.addWidget(f)
    return f, lay


def section(text: str) -> QLabel:
    """Section heading: small uppercase micro-label (0.6.0 parchment
    theme). The text itself stays plain; only the case changes."""
    lbl = QLabel(text.upper())
    lbl.setObjectName("Section")
    return lbl


def subtle(text: str, wrap: bool = True) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("Subtle")
    lbl.setWordWrap(wrap)
    return lbl


def ghost(text: str) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("Ghost")
    return b


def make_view(model: RowModel, spark_cols=(), badge_cols=(), stretch_col: int | None = 1,
              sortable: bool = True, fixed_widths: dict | None = None,
              rank_col: int | None = None) -> tuple[QTableView, SortProxy]:
    """Build a sortable table view.

    fixed_widths: {column: px} for compact numeric/badge columns. Without
    them those columns use ResizeToContents, whose widths grow with the
    widest value and squeeze the stretch (name) column until names elide
    ("Soul Core of Qu…") at ordinary window widths. Fixed widths cap them
    so the stretch column gets everything that is left.
    rank_col: column whose "#" shows the row's position in the current
    sort (see RankDelegate), instead of the stored score rank.
    """
    proxy = SortProxy()
    proxy.setSourceModel(model)
    v = QTableView()
    v.setModel(proxy)
    v.setSortingEnabled(sortable)
    v.setAlternatingRowColors(True)
    v.setSelectionBehavior(QAbstractItemView.SelectRows)
    v.setSelectionMode(QAbstractItemView.SingleSelection)
    v.setEditTriggers(QAbstractItemView.NoEditTriggers)
    v.verticalHeader().setVisible(False)
    v.verticalHeader().setDefaultSectionSize(56)
    v.setShowGrid(False)
    v.setWordWrap(False)
    v.setIconSize(v.iconSize().__class__(24, 24))
    hdr = v.horizontalHeader()
    hdr.setSectionResizeMode(QHeaderView.ResizeToContents)
    hdr.setHighlightSections(False)
    if stretch_col is not None:
        hdr.setSectionResizeMode(stretch_col, QHeaderView.Stretch)
        # Stretch distributes space in proportion to current sizes; without
        # a starting width the name column was squeezed to ~55px by the
        # ResizeToContents columns around it (names rendered blank).
        hdr.resizeSection(stretch_col, 280)
    for c in spark_cols:
        v.setItemDelegateForColumn(c, SparklineDelegate(v))
        hdr.setSectionResizeMode(c, QHeaderView.Fixed)
        v.setColumnWidth(c, 64)
    for c in badge_cols:
        v.setItemDelegateForColumn(c, BadgeDelegate(v))
        hdr.setSectionResizeMode(c, QHeaderView.Fixed)
        v.setColumnWidth(c, 88)
    # Fixed widths run last so they win over the delegate defaults
    # above: the Signal badge needs 78px ("FAST SELL"), the Keep badge
    # only 52px ("KEEP"). Without this the two badge columns took 88px
    # each and squeezed the Item column until names truncated.
    for c, w in (fixed_widths or {}).items():
        hdr.setSectionResizeMode(c, QHeaderView.Fixed)
        v.setColumnWidth(c, w)
    if rank_col is not None:
        v.setItemDelegateForColumn(rank_col, RankDelegate(v))
    return v, proxy


def notify_send(title: str, msg: str) -> None:
    if shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "-a", "PoE 2 Market", title, msg])


__all__ = ["card", "section", "subtle", "ghost", "make_view", "notify_send", "set_empty_hint"]
