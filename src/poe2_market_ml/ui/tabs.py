"""Shared tab-building helpers (moved out of main.py in 0.3.0).

Small factories for the card / section / button / table-view pieces every
tab uses, so main.py holds the window logic and these hold the repetition.
"""
from __future__ import annotations

import shutil
import subprocess

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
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


def _stretch_floor_px(view, stretch_col: int) -> int:
    """Minimum width for a stretch (name) column, measured from the
    widget itself: the widest cell in the column plus room for its
    icon and padding — the same measure the smoke test uses to decide
    a name is truncated. Clamped so one freakishly long name cannot
    blow the table up, and so the floor never drops below readable.
    The cap is 480px, the same bound a drag clamps to: a chain-table
    loop like "Orb of Alchemy → Orb of Chance → Orb of Alchemy"
    needs ~345px, and the old 320px cap clipped it at 1000x600."""
    need = view.sizeHintForColumn(stretch_col) + 34
    return max(120, min(need, 480))


def _adjust_stretch(view) -> None:
    """Keep a stretch column usable (0.9.1).

    When the viewport is too narrow for the other columns at their
    fitted widths plus the stretch floor, the stretch column goes
    Interactive at its floor width, so the table scrolls horizontally
    instead of crushing the names; when there is room again it goes
    back to Stretch and fills the table. A setColumnWidth floor alone
    does not survive a window resize — Qt's stretch logic reclaims a
    manually widened stretch section on the next resize — so the mode
    switch is what holds it. The table also needs per-pixel
    horizontal scrolling for the scrollbar to work at all: the
    default per-item mode only ever scrolls by whole columns."""
    sc = getattr(view, "_stretch_col", None)
    floor = getattr(view, "_stretch_floor", None)
    if sc is None or floor is None or getattr(view, "_adjusting", False):
        return
    if view.viewport().width() <= 0:
        return
    hdr = view.horizontalHeader()
    view._adjusting = True
    try:
        others = sum(view.columnWidth(c) for c in range(hdr.count()) if c != sc)
        if view.viewport().width() < others + floor:
            if hdr.sectionResizeMode(sc) == QHeaderView.Stretch:
                hdr.setSectionResizeMode(sc, QHeaderView.Interactive)
                view.setColumnWidth(sc, floor)
        elif hdr.sectionResizeMode(sc) != QHeaderView.Stretch:
            hdr.setSectionResizeMode(sc, QHeaderView.Stretch)
    finally:
        view._adjusting = False


class _StretchAdjustFilter(QObject):
    """Re-check the stretch floor after the view is resized: the
    resize event itself still carries the old width, so the check
    runs deferred, once per resize."""

    def __init__(self, view):
        super().__init__(view)
        self._view = view
        self._pending = False

    def eventFilter(self, watched, event):  # noqa: N802
        if event.type() == QEvent.Resize and not self._pending:
            self._pending = True
            QTimer.singleShot(0, self._run)
        return False

    def _run(self):
        self._pending = False
        _adjust_stretch(self._view)


class ResizeGripHeader(QHeaderView):
    """A header whose dividers are visible and easy to grab (0.9.1).

    Qt's native resize zone is a few pixels around a divider, and the
    theme drew no divider at all, so resizing a column meant hunting
    for an invisible line. This header widens the grab zone to 8px on
    each side of a divider, shows the split cursor there, and drives
    the resize itself: a dragged column can never go narrower than
    its own header (measured with sectionSizeHint, in the header's
    own font), so dragging cannot clip a header. Double-click a
    divider auto-fits that column. Clicks away from a divider behave
    exactly as before — a click sorts, a divider click does nothing.

    0.9.2: a header installed with setHorizontalHeader defaults to
    sectionsClickable == False — QTableView only turns clicking on
    for the header it creates itself — so the 0.9.1 header never
    emitted sectionPressed / sectionClicked and no click sorted.
    That is the whole regression: the mouse-handler overrides were
    innocent (a plain swapped-in QHeaderView, and even a logging-only
    subclass, sort no better). This class turns clicking on in
    __init__ so every table that installs one sorts.
    """

    GRIP_PX = 8
    MAX_WIDTH = 480

    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)
        self.setMouseTracking(True)
        # A swapped-in header is not clickable by default (see the
        # class docstring); without this no header click sorts.
        self.setSectionsClickable(True)
        self._drag_section = -1
        self._drag_start_x = 0
        self._drag_start_w = 0
        # callable(section) -> None, set by make_view /
        # make_widget_table_resizable: auto-fit one column.
        self.fit_section = None

    def _resizable_boundary(self, x: int) -> int:
        """Nearest divider within the grip zone, as the section to
        resize: the Interactive section left of it, or the one right
        of it when the left one is not resizable (a Stretch column).
        -1 when the point is not near a resizable divider."""
        for c in range(self.count()):
            edge = self.sectionPosition(c) + self.sectionSize(c)
            if abs(x - edge) <= self.GRIP_PX:
                if self.sectionResizeMode(c) == QHeaderView.Interactive:
                    return c
                if c + 1 < self.count() and self.sectionResizeMode(c + 1) == QHeaderView.Interactive:
                    return c + 1
                return -1
        return -1

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton:
            sec = self._resizable_boundary(int(event.position().x()))
            if sec >= 0:
                self._drag_section = sec
                self._drag_start_x = int(event.position().x())
                self._drag_start_w = self.sectionSize(sec)
                self.setCursor(Qt.SplitHCursor)
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._drag_section >= 0:
            lo = self.sectionSizeHint(self._drag_section)
            new_w = max(lo, min(self.MAX_WIDTH,
                                self._drag_start_w + (int(event.position().x()) - self._drag_start_x)))
            self.resizeSection(self._drag_section, new_w)
            return
        sec = self._resizable_boundary(int(event.position().x()))
        self.setCursor(Qt.SplitHCursor if sec >= 0 else Qt.ArrowCursor)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if self._drag_section >= 0:
            self._drag_section = -1
            self.setCursor(Qt.ArrowCursor)
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        sec = self._resizable_boundary(int(event.position().x()))
        if sec >= 0 and self.fit_section is not None:
            self.fit_section(sec)
            return
        super().mouseDoubleClickEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self.setCursor(Qt.ArrowCursor)
        super().leaveEvent(event)


def fit_column_widths(view, min_widths=None, max_widths=None, fit_headers=False,
                      column=None, stretch_floor=False) -> None:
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

    The Advisor keeps fit_headers off in 0.9.0 because its 11
    non-stretch columns total ~840px of header width against an 860px
    viewport at 1280x800, so the header-aware fit widened every
    column to its header and crushed the Item column to 25px, failing
    the smoke check. 0.9.1 turns it on for the Advisor too, and
    solves the crush the other way: stretch_floor gives the stretch
    (name) column a real minimum width measured from its own widest
    cell, and when the viewport cannot hold the fitted columns plus
    that floor the stretch column goes Interactive at the floor so
    the table scrolls horizontally instead of crushing the names
    (see _adjust_stretch). The Advisor's "Vol (Div)" header is
    shortened to "Vol" for the same reason — it saves ~40px and its
    full meaning already lives in the tooltip.

    With fit_headers, a column the user dragged (or a restored saved
    width) is never shrunk by the fit — but it is widened when it
    clips its own content or header. That matters because a
    layout-driven resize during tab build used to be saved as if the
    user had dragged it, freezing narrow widths that no refresh could
    ever correct; the fit-as-floor corrects those on the next refresh
    while keeping genuinely wider user widths untouched.

    column: fit one column only (double-click a divider to auto-fit
    it). stretch_floor: enforce the stretch-column floor described
    above, and re-check it after the fit.
    """
    hdr = view.horizontalHeader()
    manual = getattr(view, "_manual_cols", None) or set()
    stretch_col = getattr(view, "_stretch_col", None)
    if stretch_floor and stretch_col is not None:
        view._stretch_floor = _stretch_floor_px(view, stretch_col)
    cols = [column] if column is not None else list(range(hdr.count()))
    view._fitting = True
    try:
        for c in cols:
            if hdr.sectionResizeMode(c) == QHeaderView.Fixed:
                continue
            if c == stretch_col and stretch_floor:
                fitted = view._stretch_floor
            elif hdr.sectionResizeMode(c) == QHeaderView.Stretch:
                continue
            else:
                lo = (min_widths or {}).get(c, 36)
                hi = (max_widths or {}).get(c, 200)
                need = view.sizeHintForColumn(c) + 6
                if fit_headers:
                    need = max(need, hdr.sectionSizeHint(c))
                fitted = max(lo, min(need, hi))
            if c in manual and column is None:
                # A refresh never undoes a width the user chose. But
                # a single-column fit only ever comes from
                # double-clicking that column's divider (see
                # fit_section) — the user explicitly asking for the
                # fit — so it bypasses the manual guard below and
                # sets the fitted width. Without this a dragged
                # column could never be auto-fitted back: the fit
                # refused to touch it at all on fit_headers=False
                # tables, and only ever widened it on fit_headers
                # ones.
                if fit_headers or (c == stretch_col and stretch_floor):
                    view.setColumnWidth(c, max(view.columnWidth(c), fitted))
            else:
                view.setColumnWidth(c, fitted)
    finally:
        view._fitting = False
    if stretch_floor and stretch_col is not None:
        _adjust_stretch(view)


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
        if getattr(view, "_fitting", False) or getattr(view, "_adjusting", False):
            return
        if view.horizontalHeader().sectionResizeMode(section) == QHeaderView.Stretch:
            return
        view._manual_cols.add(section)
        save_table_widths(view, settings, key)

    view.horizontalHeader().sectionResized.connect(_on_resized)


def make_view(model: RowModel, spark_cols=(), badge_cols=(), stretch_col: int | None = 1,
              sortable: bool = True, fixed_widths: dict | None = None,
              rank_col: int | None = None, settings=None, widths_key: str | None = None,
              max_widths: dict | None = None, fit_headers: bool = False,
              stretch_floor: bool = False) -> tuple[QTableView, SortProxy]:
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

    0.9.1: every table gets a ResizeGripHeader (visible dividers, an
    8px grab zone, no clipping by dragging) and per-pixel horizontal
    scrolling — the default per-item mode only ever scrolls by whole
    columns, so a table whose columns overflowed its viewport could
    not be scrolled at all. stretch_floor enforces the stretch
    column's floor (see fit_column_widths); pass it together with
    fit_headers on tables whose stretch column used to get crushed.
    """
    proxy = SortProxy()
    proxy.setSourceModel(model)
    v = QTableView()
    # 0.9.1: the ResizeGripHeader must be installed BEFORE setModel,
    # like the default header is: a header swapped in after the model
    # is set never recalculates its Stretch section (it kept the
    # 280px start width through every later resize, failing the
    # 0.7.4 restored-widths clamp test), while one installed first
    # distributes the leftover viewport width to the stretch column
    # exactly like the default header.
    v.setHorizontalHeader(ResizeGripHeader(Qt.Horizontal, v))
    v.setModel(proxy)
    v.setSortingEnabled(sortable)
    v.setAlternatingRowColors(True)
    v.setSelectionBehavior(QAbstractItemView.SelectRows)
    v.setSelectionMode(QAbstractItemView.SingleSelection)
    v.setEditTriggers(QAbstractItemView.NoEditTriggers)
    v.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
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
    v._stretch_col = stretch_col
    v._fit_kwargs = {"min_widths": fixed_widths, "max_widths": max_widths,
                     "fit_headers": fit_headers, "stretch_floor": stretch_floor}
    hdr.fit_section = lambda c: fit_column_widths(v, column=c, **v._fit_kwargs)
    if stretch_floor:
        v._stretch_filter = _StretchAdjustFilter(v)
        v.installEventFilter(v._stretch_filter)

    def _mark_manual(section: int, _old: int, _new: int) -> None:
        if getattr(v, "_fitting", False) or getattr(v, "_adjusting", False):
            return
        if hdr.sectionResizeMode(section) == QHeaderView.Stretch:
            return
        v._manual_cols.add(section)

    hdr.sectionResized.connect(_mark_manual)
    model.modelReset.connect(lambda: fit_column_widths(v, **v._fit_kwargs))
    # Fit once now, not only on the first model reset: with no rows yet
    # sizeHintForColumn returns 0 and the columns sit at the 100px
    # default section size, which crushes the stretch column to its
    # 25px minimum on a narrow window. The fit above sizes them from
    # their header text instead (fit_headers tables) or their fixed
    # minimums, so an empty table still lays out sanely.
    fit_column_widths(v, **v._fit_kwargs)
    if settings is not None and widths_key:
        persist_table_widths(v, settings, widths_key)
    return v, proxy


def notify_send(title: str, msg: str) -> None:
    if shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "-a", "PoE 2 Market", title, msg])


def make_widget_table_resizable(table, settings=None, widths_key: str | None = None,
                                fixed_cols: dict | None = None,
                                fit_headers: bool = False,
                                stretch_floor: bool = False) -> None:
    """Same resizable-column behaviour for QTableWidget tables (stash,
    watchlist, shopping list), whose columns were ResizeToContents:
    content columns become Interactive and are fitted to their contents
    after each render via fit_column_widths; ``fixed_cols`` ({column:
    px}, e.g. the delete-button column) stays Fixed. Call
    fit_column_widths(table) after filling the rows. 0.9.1: the table
    also gets the ResizeGripHeader and per-pixel horizontal scrolling
    (see make_view), and optionally the same header-aware fit and
    stretch-column floor as the QTableView tables.

    Note: the header is replaced, which deletes the old one — do not
    hold a reference to horizontalHeader() across this call; re-fetch
    it afterwards (the stash tab's sort-indicator setup does)."""
    # The caller may already have set resize modes (e.g. the Item
    # column to Stretch) on the default header; the swap below would
    # lose them, so remember them first.
    old_hdr = table.horizontalHeader()
    old_modes = {c: old_hdr.sectionResizeMode(c) for c in range(old_hdr.count())}
    table.setHorizontalHeader(ResizeGripHeader(Qt.Horizontal, table))
    table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
    hdr = table.horizontalHeader()
    for c in range(hdr.count()):
        if (fixed_cols or {}).get(c) is not None:
            hdr.setSectionResizeMode(c, QHeaderView.Fixed)
            table.setColumnWidth(c, fixed_cols[c])
        elif old_modes.get(c) == QHeaderView.Stretch:
            hdr.setSectionResizeMode(c, QHeaderView.Stretch)
        else:
            hdr.setSectionResizeMode(c, QHeaderView.Interactive)
    table._stretch_col = next(
        (c for c in range(hdr.count())
         if hdr.sectionResizeMode(c) == QHeaderView.Stretch), None)
    table._fit_kwargs = {"fit_headers": fit_headers, "stretch_floor": stretch_floor}
    hdr.fit_section = lambda c: fit_column_widths(table, column=c, **table._fit_kwargs)
    if stretch_floor:
        table._stretch_filter = _StretchAdjustFilter(table)
        table.installEventFilter(table._stretch_filter)
    if settings is not None and widths_key:
        persist_table_widths(table, settings, widths_key)


__all__ = ["card", "section", "subtle", "ghost", "make_view", "notify_send", "set_empty_hint",
           "fit_column_widths", "save_table_widths", "restore_table_widths",
           "persist_table_widths", "make_widget_table_resizable", "ResizeGripHeader"]
