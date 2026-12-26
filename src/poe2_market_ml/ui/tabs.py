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


def card(parent_layout=None, margins=(22, 22, 22, 22)) -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("Card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(*margins)
    lay.setSpacing(12)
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


def fit_column_widths(view, min_widths=None, max_widths=None, fit_headers=False) -> None:
    """Size each user-resizable column to its widest content, clamped.

    Only columns the user has not dragged by hand are fitted, so a
    refresh never undoes a width the user chose. Called when a model's
    rows are replaced; the fixed starting widths are the minimums.

    fit_headers: also cover the header text. sizeHintForColumn only
    measures cell content, so a column of short numbers under a long
    header ("Divine each", "24h volume (Div)") fitted to 47px and
    sliced its own header at every window size — and with no rows at
    all it returned 0, leaving the 100px default section size, which
    crushed the stretch column to its 25px minimum at 1000x600. The
    header's own sectionSizeHint already includes the header text
    plus the sort-indicator and padding room, measured in the header's
    own font, so it is the right floor for both cases.

    Only the tables that have room for it get fit_headers (the chain
    table and the two Price Check tables): their header and content
    widths together leave the stretch column a usable width. The
    Advisor does not — its 11 non-stretch columns total ~840px of
    header width against an 860px viewport at 1280x800, so the
    header-aware fit widened every column to its header and crushed
    the Item column to 25px, failing the smoke check. The Advisor
    keeps content-only fitting, which is the pre-0.9.0 behaviour its
    widths were tuned for.

    With fit_headers, a column the user dragged (or a restored saved
    width) is never shrunk by the fit — but it is widened when it
    clips its own content or header. That matters because a
    layout-driven resize during tab build used to be saved as if the
    user had dragged it, freezing narrow widths that no refresh could
    ever correct; the fit-as-floor corrects those on the next refresh
    while keeping genuinely wider user widths untouched.
    """
    hdr = view.horizontalHeader()
    manual = getattr(view, "_manual_cols", None) or set()
    view._fitting = True
    try:
        for c in range(hdr.count()):
            if hdr.sectionResizeMode(c) in (QHeaderView.Stretch, QHeaderView.Fixed):
                continue
            lo = (min_widths or {}).get(c, 36)
            hi = (max_widths or {}).get(c, 200)
            need = view.sizeHintForColumn(c) + 6
            if fit_headers:
                need = max(need, hdr.sectionSizeHint(c))
            fitted = max(lo, min(need, hi))
            if c in manual:
                if fit_headers:
                    view.setColumnWidth(c, max(view.columnWidth(c), fitted))
            else:
                view.setColumnWidth(c, fitted)
    finally:
        view._fitting = False


def save_table_widths(view, settings, key: str) -> None:
    """Persist the widths of the resizable columns under ``table_widths/<key>``."""
    widths = [view.columnWidth(c) for c in range(view.horizontalHeader().count())]
    settings.setValue(f"table_widths/{key}", ",".join(map(str, widths)))


def restore_table_widths(view, settings, key: str) -> None:
    """Restore saved widths, clamped so a wide column cannot push the
    rest off-screen with no way back: each column at most 240px and the
    resizable columns together at most 720px, leaving room for the
    stretch column at the 1000px minimum window width."""
    raw = settings.value(f"table_widths/{key}", "", type=str) or ""
    try:
        saved = [int(p) for p in raw.split(",") if p.strip()]
    except ValueError:
        return
    hdr = view.horizontalHeader()
    manual = getattr(view, "_manual_cols", None) or set()
    view._manual_cols = manual
    total = 0
    for c, w in enumerate(saved):
        if c >= hdr.count():
            break
        if hdr.sectionResizeMode(c) in (QHeaderView.Stretch, QHeaderView.Fixed):
            continue
        if total >= 720:
            # Cap reached: leave the remaining columns at their default
            # minimum instead of widening them — Qt enforces a per-column
            # floor (the header text, ~38px), so forcing a small width
            # here would still overshoot the cap.
            break
        if total + w > 720:
            w = max(24, 720 - total)
        view.setColumnWidth(c, max(24, min(w, 240)))
        manual.add(c)
        total += view.columnWidth(c)


def persist_table_widths(view, settings, key: str) -> None:
    """Restore saved widths for a table and save them whenever the user
    drags a header edge. Programmatic resizes (fit/restore) are not
    treated as manual: the handler ignores resizes while the view is
    being fitted, and skips the stretch column, whose size the layout
    owns."""
    if not hasattr(view, "_manual_cols"):
        view._manual_cols = set()
    restore_table_widths(view, settings, key)

    def _on_resized(section: int, _old: int, _new: int) -> None:
        if getattr(view, "_fitting", False):
            return
        if view.horizontalHeader().sectionResizeMode(section) == QHeaderView.Stretch:
            return
        view._manual_cols.add(section)
        save_table_widths(view, settings, key)

    view.horizontalHeader().sectionResized.connect(_on_resized)


def make_view(model: RowModel, spark_cols=(), badge_cols=(), stretch_col: int | None = 1,
              sortable: bool = True, fixed_widths: dict | None = None,
              rank_col: int | None = None, settings=None, widths_key: str | None = None,
              max_widths: dict | None = None, fit_headers: bool = False) -> tuple[QTableView, SortProxy]:
    """Build a sortable table view.

    fixed_widths: {column: px} starting widths for compact numeric/badge
    columns. Without them those columns use ResizeToContents, whose widths
    grow with the widest value and squeeze the stretch (name) column until
    names elide ("Soul Core of Qu…") at ordinary window widths. Fixed
    widths cap them so the stretch column gets everything that is left.

    0.7.4: those widths are starting widths, not caps. Every non-stretch
    column is Interactive, so the user can drag a header edge wider —
    the Ex column at 52px truncated Mirror of Kalandra's "499,123" to
    "499..." with no way to see it. On each model reset the columns the
    user has not dragged are fitted to their widest content (clamped to
    the fixed width at minimum, 200px at most), so the defaults already
    show full values. A dragged column is never shrunk by the fit; on
    fit_headers tables the fit still widens one if it clips its own
    content or header (see fit_column_widths). Dragged widths persist
    across restarts via QSettings when ``settings`` and ``widths_key``
    are given; clicking a header still sorts, dragging an edge resizes.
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
    hdr.setSectionResizeMode(QHeaderView.Interactive)
    hdr.setHighlightSections(False)
    if stretch_col is not None:
        hdr.setSectionResizeMode(stretch_col, QHeaderView.Stretch)
        # Stretch distributes space in proportion to current sizes; without
        # a starting width the name column was squeezed to ~55px by the
        # ResizeToContents columns around it (names rendered blank).
        hdr.resizeSection(stretch_col, 280)
    for c in spark_cols:
        v.setItemDelegateForColumn(c, SparklineDelegate(v))
        v.setColumnWidth(c, 64)
    for c in badge_cols:
        v.setItemDelegateForColumn(c, BadgeDelegate(v))
        v.setColumnWidth(c, 88)
    # Fixed widths run last so they win over the delegate defaults
    # above: the Signal badge needs 78px ("FAST SELL"), the Keep badge
    # only 52px ("KEEP"). Without this the two badge columns took 88px
    # each and squeezed the Item column until names truncated.
    for c, w in (fixed_widths or {}).items():
        v.setColumnWidth(c, w)
    if rank_col is not None:
        v.setItemDelegateForColumn(rank_col, RankDelegate(v))

    if not hasattr(v, "_manual_cols"):
        v._manual_cols = set()

    def _mark_manual(section: int, _old: int, _new: int) -> None:
        if getattr(v, "_fitting", False):
            return
        if hdr.sectionResizeMode(section) == QHeaderView.Stretch:
            return
        v._manual_cols.add(section)

    hdr.sectionResized.connect(_mark_manual)
    model.modelReset.connect(
        lambda: fit_column_widths(v, min_widths=fixed_widths, max_widths=max_widths,
                                  fit_headers=fit_headers))
    # Fit once now, not only on the first model reset: with no rows yet
    # sizeHintForColumn returns 0 and the columns sit at the 100px
    # default section size, which crushes the stretch column to its
    # 25px minimum on a narrow window. The fit above sizes them from
    # their header text instead (fit_headers tables) or their fixed
    # minimums, so an empty table still lays out sanely.
    fit_column_widths(v, min_widths=fixed_widths, max_widths=max_widths,
                      fit_headers=fit_headers)
    if settings is not None and widths_key:
        persist_table_widths(v, settings, widths_key)
    return v, proxy


def notify_send(title: str, msg: str) -> None:
    if shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "-a", "PoE 2 Market", title, msg])


def make_widget_table_resizable(table, settings=None, widths_key: str | None = None,
                                fixed_cols: dict | None = None) -> None:
    """Same resizable-column behaviour for QTableWidget tables (stash,
    watchlist, shopping list), whose columns were ResizeToContents:
    content columns become Interactive and are fitted to their contents
    after each render via fit_column_widths; ``fixed_cols`` ({column:
    px}, e.g. the delete-button column) stays Fixed. Call
    fit_column_widths(table) after filling the rows."""
    hdr = table.horizontalHeader()
    for c in range(hdr.count()):
        if (fixed_cols or {}).get(c) is not None:
            hdr.setSectionResizeMode(c, QHeaderView.Fixed)
            table.setColumnWidth(c, fixed_cols[c])
        elif hdr.sectionResizeMode(c) != QHeaderView.Stretch:
            hdr.setSectionResizeMode(c, QHeaderView.Interactive)
    if settings is not None and widths_key:
        persist_table_widths(table, settings, widths_key)


__all__ = ["card", "section", "subtle", "ghost", "make_view", "notify_send", "set_empty_hint",
           "fit_column_widths", "save_table_widths", "restore_table_widths",
           "persist_table_widths", "make_widget_table_resizable"]
