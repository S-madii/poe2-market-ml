"""PoE 2 Market & Farm Advisor - desktop app."""
from __future__ import annotations

import datetime
import json
import math
import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import QSettings, QStringListModel, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QColor, QDesktopServices, QFont, QFontMetrics, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from poe2_market_ml.config import (
    APP_VERSION,
    DEFAULT_LEAGUE,
    FLIP_MIN_LIQUIDITY,
    FLIP_MIN_PROFIT_EX,
    FLIP_MIN_ROI_PCT,
    FLIP_MIN_VOLUME_DIVINE,
    KNOWN_LEAGUES,
    MIN_FORCED_REFRESH_INTERVAL_SECONDS,
    ML_TRAIN_TIMEOUT_SECONDS,
    TAB_SHORTCUT_KEYS,
    WORKER_TIMEOUT_SECONDS,
    is_known_league,
    ml_enabled,
    setup_logging,
    validate_league,
)
from poe2_market_ml.domain.act_mapper import ACTS
from poe2_market_ml.domain.buy_advisor import BuyOpportunity, find_buy_opportunities, summarize_shopping_list
from poe2_market_ml.domain.exporter import export_rows, flip_rows, ledger_rows, sell_plan_rows, stash_rows
from poe2_market_ml.domain.ledger import SaleRecord, log_plan_sale, profit_per_item, summarize_sales, undo_sale
from poe2_market_ml.domain.indicators import (
    MIN_DAYS as INDICATOR_MIN_DAYS,
    bollinger,
    build_daily_closes,
    change_24h,
    display_change_7d,
    liquid_movers,
    moving_average,
    rsi,
    rsi_label,
)
from poe2_market_ml.domain.marketmap import treemap_tiles
from poe2_market_ml.domain.portfolio import value_portfolio
from poe2_market_ml.platform.clipboard_watch import ClipboardWatcher, ParsedItem
from poe2_market_ml.data.fetcher import EXCHANGE_CATEGORIES, MarketData, MarketItem
from poe2_market_ml.data.icons import IconCache
from poe2_market_ml.domain.ml_engine import (
    SPIKE_THRESHOLD, PriceForecaster, Recommendation, goal_in_exalts, liquidity_score, rank_for_stage,
)
from poe2_market_ml.domain.planner import GOLD_FEE_NOTE, Flip, SellStep, check_watchlist, compute_net_worth, find_flips, plan_sales
from poe2_market_ml.domain.chains import diversify_chains, evaluate_user_loop, find_chains
from poe2_market_ml.domain.pricecheck import check_price, exchange_ratios, search_maps
from poe2_market_ml.domain.xp_tracker import XpEntry, validate_entry, xp_summary
from poe2_market_ml.platform.clipboard_watch import parse_item_text
from poe2_market_ml.data.storage import APP_DIR, CACHE_TTL_SECONDS, DATA_DIR, MarketDatabase
from poe2_market_ml.platform import desktop_integration
from poe2_market_ml.ui.tabs import (
    card,
    fit_column_widths,
    ghost,
    make_view,
    make_widget_table_resizable,
    notify_send,
    section,
    set_empty_hint,
    subtle,
)
from poe2_market_ml.ui.theme import GOLD, GREEN, MUTED, RED, load_fonts
from poe2_market_ml.ui.widgets import (
    OBJ_ROLE,
    THEME,
    Col,
    KpiCard,
    PriceChart,
    RowModel,
    TreemapView,
    app_icon,
    fmt_ex,
    fmt_pct,
    liq_color,
    pct_color,
)
from poe2_market_ml.data.sync import maybe_auto_sync
from poe2_market_ml.domain.updater import (
    RELEASES_URL,
    extract_archive,
    install_info,
    linux_install_script,
    run_linux_install,
    update_stage_dir,
    windows_update_script,
)
from poe2_market_ml.worker import (
    BackfillWorker, DataWorker, LoadResult, MLWorker, PatchNotesWorker, ScoutWorker,
    SnapshotSyncWorker, UpdateCheckWorker, UpdateDownloadWorker,
)

import sys as _sys
_sys.path.insert(0, str(APP_DIR / "scripts"))
import collector

log = setup_logging()

# 0.7.3: the Linux release is built on Ubuntu, so the bundled OpenSSL
# looks for Ubuntu's CA cert path and TLS fails on other distros
# (Arch: SSLCertVerificationError on every request). Point
# SSL_CERT_FILE at the certifi bundle shipped inside the app, unless
# the user set their own. Runs here, at import, so it is in place
# before any worker thread or fetcher can open a TLS connection.
from poe2_market_ml.certs import ensure_bundled_ca_bundle

ensure_bundled_ca_bundle()

# Stage combo display names (0.8.1): the combo shows the short name,
# the full stage name is the item data and stays the key everywhere
# else (drop rules, settings, advisor text). The full names need
# 209px in the combo and were capped at 150px, so they clipped to
# "Interludes (Lv 5…" even on a wide window. The short names keep
# the level range and fit the header at 1000px.
STAGE_DISPLAY = {
    "Act 1 (Lv 1–16)": "Act 1 (1–16)",
    "Act 2 (Lv 17–32)": "Act 2 (17–32)",
    "Act 3 (Lv 33–45)": "Act 3 (33–45)",
    "Act 4 (Lv 46–54)": "Act 4 (46–54)",
    "Interludes (Lv 55–64)": "Interludes (55–64)",
    "Early Maps (Lv 65–74)": "Early Maps (65–74)",
    "Endgame Maps (Lv 75+)": "Endgame (75+)",
}
# The display map must cover every stage the drop rules know; a
# stage missing here would have no combo entry at all.
if set(STAGE_DISPLAY) != set(ACTS):
    raise RuntimeError(
        f"STAGE_DISPLAY keys {sorted(STAGE_DISPLAY)} do not match "
        f"drop-rule stages {sorted(ACTS)}")


def combo_text_width(combo: QComboBox) -> int:
    """Width a combo needs to show its longest item in full.

    Measured with the themed font (Spectral 15px), not the widget's
    font at build time: the theme font only reaches the widget when
    it is polished on show, and the combo's own size hints at build
    time use the smaller default font. The frame overhead (padding,
    drop-down arrow) comes from the combo's own hints, so no number
    here is hard-coded.
    """
    themed = QFont("Spectral")
    themed.setPixelSize(15)
    tfm = QFontMetrics(themed)
    items = [combo.itemText(i) for i in range(combo.count())]
    longest = max(tfm.horizontalAdvance(t) for t in items)
    fm = combo.fontMetrics()
    overhead = combo.minimumSizeHint().width() - max(fm.horizontalAdvance(t) for t in items)
    # 2px breathing room: the themed font measured here and the font
    # the polished widget ends up with can differ by a pixel.
    return longest + overhead + 2

# Stash table columns (must match _build_stash_tab header order):
# 0 Item / 1 Qty / 2 Keep / 3 Each (Ex) / 4 Total (Ex) / 5 Forecast / 6 remove.
STASH_SORT_COLUMNS = ("Item", "Qty", "Keep", "Each (Ex)", "Total (Ex)", "Forecast")


def sort_stash_entries(entries, prices: dict, forecasts: dict, col: int, order) -> list:
    """Sort stash entries for display — the table is re-rendered from the
    sorted entries, never by QTableWidget.sortItems() moving cell widgets
    around (that would detach the Qty/Keep spinboxes from their rows).

    prices: item_id -> Exalt value; forecasts: item_id -> forecast %.
    order is a Qt.SortOrder; numeric columns sort descending on a first
    click is handled by the caller (_on_stash_sort), this function just
    applies the given order.
    """
    from PySide6.QtCore import Qt as _Qt

    def key(e):
        if col == 0:
            return e.name.lower()
        if col == 1:
            return e.qty
        if col == 2:
            return e.keep_qty
        if col == 3:
            return prices.get(e.item_id, 0.0)
        if col == 4:
            return prices.get(e.item_id, 0.0) * e.qty
        if col == 5:
            return forecasts.get(e.item_id, 0.0)
        return e.name.lower()

    return sorted(entries, key=key, reverse=(order == _Qt.DescendingOrder))


class SoldDialog(QDialog):
    """One confirmation for the one-click Sold flow (0.5.0).

    Qty defaults to the plan step, price to the current Exalt value.
    Cost is not asked here: a plan step has no cost basis, so the sale
    is logged with cost unknown and its profit stays blank.
    """

    def __init__(self, parent, step: SellStep) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Sold: {step.item.name}")
        self.step = step
        form = QFormLayout(self)
        form.addRow("Item:", QLabel(f"{step.qty}× {step.item.name} (plan step)"))
        self.qty = QSpinBox()
        self.qty.setRange(1, step.qty)
        self.qty.setValue(step.qty)
        form.addRow("Qty sold:", self.qty)
        self.price = QDoubleSpinBox()
        self.price.setRange(0, 1000000)
        self.price.setDecimals(2)
        self.price.setSuffix(" Ex each")
        self.price.setValue(round(step.item.exalt_value, 2))
        form.addRow("Sold at:", self.price)
        self.notes = QLineEdit()
        self.notes.setPlaceholderText("Notes (optional)")
        form.addRow("Notes:", self.notes)
        form.addRow("", QLabel("Cost: unknown — profit will be blank, not guessed."))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self) -> tuple[int, float, str]:
        return self.qty.value(), float(self.price.value()), self.notes.text().strip()


# ================================================================= main window
class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("PoE 2 Market & Farm Advisor")
        self.setWindowIcon(app_icon())
        # 0.8.0: bundled Cinzel/Spectral, registered once a QApplication
        # exists (main() also calls it; this covers the smoke script and
        # tests, which build the window directly).
        load_fonts()
        # 0.3.3: the window used to start at 1380x860 with a layout-driven
        # minimum of ~1198x1039. The detail panel alone needed ~695px
        # tall, so on a 1366x768 / 1280x800 screen it opened taller than
        # the screen, the status bar and the detail panel's chart/buttons
        # were off-screen, and Qt refused to shrink the window below its
        # minimum. Start at a size that fits the available screen, with an
        # explicit minimum the window can actually shrink to.
        self.setMinimumSize(1000, 600)
        screen = QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else None
        if avail is not None:
            self.resize(min(1280, avail.width() - 40), min(760, avail.height() - 40))
        else:
            self.resize(1280, 760)

        self.settings = QSettings("poe2-market-ml", "advisor")
        self.db = MarketDatabase()
        try:
            removed = self.db.prune_snapshots()
            if removed:
                log.info("pruned %d old snapshots on startup", removed)
        except Exception:
            log.exception("snapshot pruning failed on startup")
        self.icons = IconCache(self)
        self.icons.icon_ready.connect(self._on_icon_ready)
        self._last_forced_refresh = 0.0
        self._last_item_names: list[str] = []
        self._built_tabs: set[int] = set()
        self.market: MarketData | None = None
        self.by_id: dict[str, MarketItem] = {}
        self.by_name: dict[str, MarketItem] = {}
        self.forecaster = PriceForecaster()
        self.flips: list[Flip] = []
        self.recs: list[Recommendation] = []
        # Item explicitly opened from the Market Map: always gets an
        # Advisor row (see rank_for_stage include_item_id). Cleared
        # when the user changes an Advisor filter by hand.
        self._adv_include_item_id: str | None = None
        self.worker: DataWorker | None = None
        # Load watchdog (0.3.1): a load that never reports back used to leave
        # the UI on "Loading…" forever with nothing in the log. The timer
        # below surfaces that instead; the thread itself is never killed.
        self._load_seq = 0
        self._load_started_at = 0.0
        self._load_timed_out = False
        self._load_watchdog = QTimer(self)
        self._load_watchdog.setSingleShot(True)
        self._load_watchdog.timeout.connect(self._on_load_timeout)
        # ML training (0.3.2): runs after the data load, on its own thread.
        # Prices must never wait for it, so it has its own worker, timeout
        # and "pending retrain" flag instead of sharing the load watchdog.
        self._ml_worker: MLWorker | None = None
        self._backfill_worker: BackfillWorker | None = None
        self._backfill_seq = 0
        self._sync_worker: SnapshotSyncWorker | None = None
        self._sync_seq = 0
        # 0.6.0: poe2scout cross-check prices (name -> Ex), fetched after
        # each load on its own thread; poe.ninja stays the source of truth.
        self.scout_prices: dict[str, float] = {}
        self._scout_worker: ScoutWorker | None = None
        self._scout_seq = 0
        self._scout_failed = False
        self._ml_training = False
        self._ml_pending = False
        self._ml_pending_items: list = []
        self._ml_seq = 0
        self._last_load_res: LoadResult | None = None
        self._ml_timeout = QTimer(self)
        self._ml_timeout.setSingleShot(True)
        self._ml_timeout.timeout.connect(self._on_ml_timeout)
        self.selected_item: MarketItem | None = None
        self.last_parsed: ParsedItem | None = None
        self.last_parsed_item: MarketItem | None = None
        self._really_quit = False
        self._close_pending = False  # a deferred close is waiting on workers
        self._shutting_down = False  # set by _stop_workers: start no new work
        self._stash_loading = False
        # 0.5.0: the last sale logged from the Sell plan, for Undo.
        self._last_sale: SaleRecord | None = None
        # Stash sort (0.3.2): get_stash() returns name order, so the default
        # sort is Item ascending. Clicking a header sorts the underlying
        # entries and re-renders; see sort_stash_entries().
        from PySide6.QtCore import Qt as _Qt
        self._stash_sort_col = 0
        self._stash_sort_order = _Qt.AscendingOrder

        # 0.7.5: in-app updates. The check runs once at startup and at
        # most once a day while the app is open; nothing installs
        # without the user clicking Update.
        self._update_release = None
        self._update_check_worker: UpdateCheckWorker | None = None
        self._update_download_worker: UpdateDownloadWorker | None = None
        self._update_check_seq = 0
        self._update_download_seq = 0
        self._update_installing = False

        # 0.7.7: patch-notes watch. The check runs shortly after startup
        # and at most once an hour while the app stays open; a failed
        # check changes nothing, and flags expire on their own. The
        # state survives restarts in QSettings. 0.7.8: the watch is
        # unavailable until a check proves a listing readable — both
        # official pages are JavaScript apps the plain HTTP client
        # cannot read, so the default is True, not "no post found".
        self._patch_state = None
        self._patch_unavailable = self.settings.value("patch_notes_unavailable", True, type=bool)
        self._patch_check_worker: PatchNotesWorker | None = None
        self._patch_check_seq = 0
        try:
            from poe2_market_ml.data.patchnotes import PatchNotesState
            self._patch_state = PatchNotesState.from_dict(
                json.loads(self.settings.value("patch_notes_state", "{}") or "{}"))
        except Exception:
            self._patch_state = None

        self._build_ui()
        self._build_tray()
        self._load_settings()

        self.clip = ClipboardWatcher(self)
        self.clip.item_copied.connect(self.on_item_copied)
        self.pc_backend.setText("Backend: " + self.clip.backend)
        self.pc_toggle.setChecked(self.settings.value("clipboard_on", True, type=bool))

        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(lambda: self.load_market(force=True))
        self._apply_refresh_interval()

        QShortcut(QKeySequence("F5"), self, activated=lambda: self.load_market(force=True))
        QShortcut(QKeySequence("Ctrl+R"), self, activated=lambda: self.load_market(force=True))
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_search)
        QShortcut(QKeySequence("Ctrl+Q"), self, activated=self._quit)
        QShortcut(QKeySequence("Ctrl+E"), self, activated=self._export_stash)
        for i, key in enumerate(TAB_SHORTCUT_KEYS):
            QShortcut(QKeySequence(f"Ctrl+{key}"), self,
                      activated=(lambda n=i: lambda: self.tabs.setCurrentIndex(n))())
        self.load_market(force=False, cache_only=True)  # show cached prices instantly, then refresh
        # 0.7.5: check for a newer release shortly after startup, then
        # at most once a day while the app stays open.
        QTimer.singleShot(8000, lambda: self._check_for_updates(manual=False))
        self._update_timer = QTimer(self)
        self._update_timer.setInterval(24 * 3600 * 1000)
        self._update_timer.timeout.connect(lambda: self._check_for_updates(manual=False))
        self._update_timer.start()
        # 0.7.7: patch-notes watch, same shape but hourly — the check
        # never blocks startup (first run 30s after launch) and never
        # runs more than once an hour while the app stays open.
        QTimer.singleShot(30000, self._check_patch_notes)
        self._patch_timer = QTimer(self)
        self._patch_timer.setInterval(3600 * 1000)
        self._patch_timer.timeout.connect(self._check_patch_notes)
        self._patch_timer.start()
    @property
    def league(self) -> str:
        return self.league_edit.currentText().strip() or DEFAULT_LEAGUE

    def _apply_league(self) -> None:
        """Validate the league before saving/loading — a typo must not
        silently fetch the wrong league's prices."""
        try:
            league = validate_league(self.league)
        except ValueError as exc:
            self._show_banner(f"League name problem: {exc}")
            self.statusBar().showMessage(str(exc))
            return
        if not is_known_league(league):
            self._show_banner(
                f"“{league}” is not in the known-league list — if poe.ninja does not "
                "know it, prices will come back empty. Check the spelling, then retry.",
                show_retry=False,
            )
        self.settings.setValue("league", league)
        self.load_market(force=False)

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        main = QVBoxLayout(root)
        main.setContentsMargins(20, 16, 20, 12)
        main.setSpacing(12)

        # header bar ------------------------------------------------------
        header = QFrame()
        header.setObjectName("HeaderBar")
        h = QHBoxLayout(header)
        h.setContentsMargins(8, 8, 8, 8)
        h.setSpacing(2)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        t = QLabel("PoE 2 Market Advisor")
        t.setObjectName("Title")
        titles.addWidget(t)
        # 0.4.0: ML is secondary. Forecasts are info only until proven useful.
        self.subtitle = subtle("poe.ninja live exchange", wrap=False)
        titles.addWidget(self.subtitle)
        h.addLayout(titles)
        h.addStretch()

        self.act_combo = QComboBox()
        for full, short in STAGE_DISPLAY.items():
            self.act_combo.addItem(short, full)
            self.act_combo.setItemData(self.act_combo.count() - 1, full, Qt.ToolTipRole)
        # Minimum, not a maximum: the layout must not squeeze it below
        # the width its longest item needs.
        self.act_combo.setMinimumWidth(combo_text_width(self.act_combo))
        self.level_spin = QSpinBox()
        self.level_spin.setRange(1, 100)
        self.level_spin.setMaximumWidth(60)
        self.goal_spin = QDoubleSpinBox()
        self.goal_spin.setRange(1, 100000)
        self.goal_spin.setDecimals(0)
        self.goal_spin.setMaximumWidth(88)
        self.goal_curr = QComboBox()
        self.goal_curr.addItems(["Exalted Orb", "Chaos Orb", "Divine Orb"])
        # Same rule as the Stage combo: wide enough for its longest
        # item. The old 128px cap was 4px short of that.
        self.goal_curr.setMaximumWidth(combo_text_width(self.goal_curr))
        for label, w in (("Stage", self.act_combo), ("Level", self.level_spin), ("Goal", self.goal_spin), ("", self.goal_curr)):
            if label:
                h.addWidget(subtle(label, wrap=False))
            h.addWidget(w)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.setToolTip("Fetch fresh prices from poe.ninja (F5 or Ctrl+R)")
        self.refresh_btn.clicked.connect(lambda: self.load_market(force=True))
        h.addSpacing(8)
        h.addWidget(self.refresh_btn)
        main.addWidget(header)

        # Data banner: source / cache age / errors, with Retry. Hidden when
        # everything is live and fresh — error states must not hide in the
        # status bar (see REVIEW-2026-12-19.md, L2/M6).
        self.banner = QLabel("")
        self.banner.setObjectName("Banner")
        self.banner.setWordWrap(True)
        self.banner.hide()
        banner_row = QHBoxLayout()
        banner_row.addWidget(self.banner, stretch=1)
        self.banner_retry = ghost("Retry")
        self.banner_retry.setToolTip("Fetch fresh prices from poe.ninja")
        self.banner_retry.clicked.connect(lambda: self.load_market(force=True))
        self.banner_retry.hide()
        banner_row.addWidget(self.banner_retry)
        main.addLayout(banner_row)

        # 0.7.5: update banner. Hidden until a newer release is found;
        # the label carries the version and the first release note,
        # Update downloads and installs it, Dismiss hides it for that
        # version only. Dev installs (run from source) get a link to
        # the release page instead of an Update button.
        self.update_banner = QFrame()
        self.update_banner.setObjectName("UpdateBanner")
        urow = QHBoxLayout(self.update_banner)
        urow.setContentsMargins(10, 6, 10, 6)
        urow.setSpacing(10)
        self.update_label = QLabel("")
        self.update_label.setObjectName("Banner")
        self.update_label.setWordWrap(True)
        urow.addWidget(self.update_label, stretch=1)
        self.update_progress = QProgressBar()
        self.update_progress.setMaximumWidth(160)
        self.update_progress.hide()
        urow.addWidget(self.update_progress)
        self.update_btn = QPushButton("Update")
        self.update_btn.setToolTip("Download and install the new version, then restart on it")
        self.update_btn.clicked.connect(self._on_update_clicked)
        urow.addWidget(self.update_btn)
        self.update_dismiss = ghost("Dismiss")
        self.update_dismiss.setToolTip("Hide this update — it will not be offered again")
        self.update_dismiss.clicked.connect(self._dismiss_update)
        urow.addWidget(self.update_dismiss)
        self.update_banner.hide()
        main.addWidget(self.update_banner)

        # KPI row ---------------------------------------------------------
        kpis = QHBoxLayout()
        kpis.setSpacing(10)
        self.k_div = KpiCard("Divine Orb")
        self.k_chaos = KpiCard("Chaos Orb")
        self.k_ex = KpiCard("Exalted Orb")
        self.k_goal = KpiCard("Your goal")
        self.k_model = KpiCard("ML forecast")
        self.k_hist = KpiCard("Price history")
        self.k_sync = KpiCard("Last sync")
        for k in (self.k_div, self.k_chaos, self.k_ex, self.k_goal, self.k_model, self.k_hist, self.k_sync):
            kpis.addWidget(k)
        main.addLayout(kpis)

        # tabs ------------------------------------------------------------
        # Advisor + Settings are built eagerly (the header/settings code
        # needs them). The other tabs are built lazily on first visit, so
        # startup stays fast and a load only refreshes the visible tab.
        self.tabs = QTabWidget()
        self._tab_builders = [
            self._build_advisor_tab,
            self._build_stash_tab,
            self._build_flips_tab,
            self._build_watch_tab,
            self._build_buy_tab,
            self._build_pricecheck_tab,
            self._build_profit_tab,
            self._build_marketmap_tab,
            self._build_portfolio_tab,
            self._build_settings_tab,
        ]
        # 0.4.0: Profit (realised-profit ledger) sits before Settings.
        # 0.6.0: Market Map and Portfolio sit between Profit and Settings.
        # Tab indices: 0 Advisor, 1 Stash, 2 Flips, 3 Watchlist, 4 Buy,
        # 5 Price Check, 6 Profit, 7 Market Map, 8 Portfolio, 9 Settings.
        for i, label in enumerate(["Advisor", "My Stash && Sell Plan", "Flip Finder",
                                   "Watchlist", "Buy && Plan", "Price Check", "Profit",
                                   "Market Map", "Portfolio", "Settings"]):
            if i in (0, 5, 9):
                self.tabs.addTab(self._tab_builders[i](), label)
                self._built_tabs.add(i)
            else:
                placeholder = QWidget()
                self.tabs.addTab(placeholder, label)
        self.tabs.currentChanged.connect(self._ensure_tab)
        main.addWidget(self.tabs, stretch=1)

        self.statusBar().showMessage("Starting…")

        for sig in (self.act_combo.currentTextChanged, self.goal_curr.currentTextChanged):
            sig.connect(self._on_context_changed)
        for sig in (self.level_spin.valueChanged, self.goal_spin.valueChanged):
            sig.connect(self._on_context_changed)

    def _ensure_tab(self, index: int) -> None:
        """Build a lazily-loaded tab on first visit, then refresh it."""
        if index in self._built_tabs or index < 0 or index >= len(self._tab_builders):
            return
        self._built_tabs.add(index)  # guard against re-entrant currentChanged
        label = self.tabs.tabText(index)
        widget = self._tab_builders[index]()
        self.tabs.blockSignals(True)
        self.tabs.removeTab(index)
        self.tabs.insertTab(index, widget, label)
        self.tabs.setCurrentIndex(index)
        self.tabs.blockSignals(False)
        self._update_completers()
        if self.market:
            for refresh in (self.refresh_stash, self.refresh_flips, self.refresh_buy,
                            self.refresh_shopping, self.refresh_watchlist, self.refresh_ledger,
                            self.refresh_exchange, self.refresh_marketmap, self.refresh_portfolio):
                try:
                    refresh()
                except AttributeError:
                    pass

    # ---------------------------------------------------------------- advisor
    def _build_advisor_tab(self) -> QWidget:
        # 0.7.0: the tab scrolls. At 1000x600 it has 327px for a bar, a
        # hint, a table and the movers card; the plain layout squeezed
        # the table to one half-visible row. Inside a scroll area the
        # table keeps a minimum height and the movers sit below the fold
        # at the minimum size instead of crushing the table.
        w = QWidget()
        outer = QVBoxLayout(w)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self.adv_scroll = scroll
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(10, 10, 10, 10)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        bar = QHBoxLayout()
        self.adv_cat = QComboBox()
        self.adv_cat.addItems(["All"] + EXCHANGE_CATEGORIES)
        self.adv_search = QLineEdit()
        self.adv_search.setPlaceholderText("Search items…  (Ctrl+F)")
        self.adv_search.setClearButtonEnabled(True)
        self.adv_liquid = QCheckBox("Hide illiquid")
        self.adv_liquid.setChecked(True)
        # 0.5.2: show only items worth keeping (core currency / crafting
        # staples, or marked Keep in the stash). Advice only — it never
        # hides items from the sell plan, only from this view.
        self.adv_keep_only = QCheckBox("Keep-worthy only")
        self.adv_keep_only.setToolTip("Show only items tagged KEEP — worth keeping for crafting/trading, sell only the surplus")
        self.adv_details = QCheckBox("Details")
        self.adv_details.setChecked(True)
        self.adv_details.setToolTip("Show or hide the item detail panel — hiding it gives the table the full width")
        self.adv_details.toggled.connect(self._toggle_adv_details)
        bar.addWidget(subtle("Category", wrap=False))
        bar.addWidget(self.adv_cat)
        bar.addWidget(self.adv_search, stretch=1)
        bar.addWidget(self.adv_liquid)
        bar.addWidget(self.adv_keep_only)
        bar.addWidget(self.adv_details)
        lay.addLayout(bar)
        self.adv_hint = subtle("")
        lay.addWidget(self.adv_hint)

        # No "Cat" column: at laptop widths the ResizeToContents columns
        # squeezed the Item column to ~55px and names rendered blank. The
        # category is in the filter above and in each row's tooltip.
        self.adv_model = RowModel([
            Col("rank", "#", "num", tooltip="Position in the current sort — 1 is the top row shown"),
            Col("name", "Item", "name"),
            Col("action", "Signal", "badge", tooltip="SELL NOW / HOLD only appear when the ML model beats the baseline"),
            Col("ex", "Ex", "num", fmt_ex),
            Col("chaos", "Ch", "num", fmt_ex),
            Col("spark", "7d", "spark"),
            Col("chg", "7d%", "num", fmt_pct, pct_color,
                tooltip="Price change over the last 7 days"),
            # "Fcst", not "24h": this column is the ML forecast of the
            # next-day change, info only. It reads 0.0% while the model
            # has not beaten the flat baseline — that is the forecast
            # being off, not a 24h price change of zero.
            Col("fc", "Fcst", "num", fmt_pct, pct_color, tooltip="Model forecast of next-day price change, info only — 0.0% while the model has not beaten the flat baseline"),
            Col("liq", "Liq", "num", lambda v: f"{v:.0f}", liq_color, tooltip="0-100, based on 24h trade volume"),
            Col("units", "Goal", "num", lambda v: f"{v:.1f}×" if v < 1e6 else "—",
                tooltip="How many you need to sell to reach your goal"),
            # 0.5.2: Keep column at the end, so the existing column
            # indices (Signal is 2, 7d % / Fcst are 6 / 7) do not move.
            Col("keep", "Keep", "badge",
                tooltip="KEEP = worth keeping for crafting/trading, sell only the surplus. Advice only — it does not change the ranking or the sell plan"),
            Col("vol", "Vol", "num", lambda v: f"{v:,.0f}",
                tooltip="24h traded volume, in Divine Orbs"),
        ], self.icons)
        # Fixed widths for every compact column (0.3.2): ResizeToContents
        # let the numeric columns grow with their widest value and squeeze
        # the Item column until names elided ("Soul Core of Qu…") at
        # ordinary window widths. Fixed caps leave the rest to Item.
        # Columns: 0 # / 1 Item (stretch) / 2 Signal / 3 Ex / 4 Ch /
        # 5 7d spark / 6 7d % / 7 24h / 8 Liq / 9 Goal / 10 Keep.
        # 0.9.1: the fit is header-aware now (fit_headers), so a width
        # saved from an earlier narrow layout can no longer freeze a
        # clipped header — the fit widens it to its header on the next
        # refresh. The header-aware fit costs ~140px against the
        # content-only widths, so the stretch floor (stretch_floor)
        # keeps Item at its widest name instead of crushing it, and
        # the table scrolls horizontally at 1000x600 with the detail
        # panel open rather than squeezing the columns. "Vol (Div)" is
        # shortened to "Vol" (tooltip carries the unit) to save ~40px.
        # 0.3.3: 7d % / 24h widened from 68px — "+1106.0%" truncated to
        # "+1106...." at 68px even though fmt_pct now drops the decimal
        # for |v| >= 100 ("+1106%").
        # 0.5.2: the Keep column takes 56px, so the other compact
        # columns give back ~56px in total (Signal 92->80, Ex/Ch
        # 64->58, 7d % 78->72, 24h 72->66, Liq 52->48, Goal 68->60) —
        # otherwise the Item column shrinks to ~186px at 1280px and
        # "Uncut Spirit Gem (Level 14)" truncates.
        self.adv_view, self.adv_proxy = make_view(
            self.adv_model, spark_cols=(5,), badge_cols=(2, 10), rank_col=0,
            fixed_widths={0: 32, 2: 78, 3: 52, 4: 52, 6: 64, 7: 54, 8: 40, 9: 48, 10: 52, 11: 80},
            settings=self.settings, widths_key="advisor",
            fit_headers=True, stretch_floor=True)
        set_empty_hint(self.adv_view, "Loading prices from poe.ninja…")
        self.adv_view.setMinimumHeight(220)
        self.adv_view.selectionModel().selectionChanged.connect(self._on_adv_selected)
        self.adv_view.doubleClicked.connect(lambda _: self._add_selected_to_stash())
        self.adv_view.horizontalHeader().sortIndicatorChanged.connect(self._on_adv_sort_changed)

        # detail panel
        # 0.3.3: this panel's content (~695px tall: fields + 220px chart +
        # buttons) used to set the whole window's minimum height, so on a
        # 768px screen the window opened taller than the screen and the
        # chart / Add to stash / Watch / Copy buttons were permanently
        # off-screen with no way to reach them. The panel now scrolls
        # vertically inside its card, so its content height no longer
        # drives the window's minimum — scroll to the bottom and the
        # buttons are always reachable, at any window height.
        detail, d = card(margins=(0, 0, 0, 0))
        # 0.8.0: the detail panel is the hero card of the Advisor view —
        # gold-dim border, lighter gradient, one emphasised element.
        detail.setObjectName("HeroCard")
        detail.setMinimumWidth(280)
        det_body = QWidget()
        bl = QVBoxLayout(det_body)
        bl.setContentsMargins(18, 22, 18, 22)
        bl.setSpacing(12)
        top = QHBoxLayout()
        self.det_icon = QLabel()
        self.det_icon.setFixedSize(52, 52)
        self.det_name = QLabel("Select an item")
        self.det_name.setObjectName("Section")
        self.det_name.setWordWrap(True)
        top.addWidget(self.det_icon)
        top.addWidget(self.det_name, stretch=1)
        bl.addLayout(top)
        self.det_price = QLabel("")
        self.det_price.setObjectName("Big")
        bl.addWidget(self.det_price)
        self.det_grid = QGridLayout()
        self.det_grid.setHorizontalSpacing(14)
        # 0.3.3: values clipped at the panel's right edge ("1.00",
        # "217,829 Divine traded", "Drop (Act 2+) (estimate)") because
        # neither grid column had a stretch: the value labels sized to
        # their unwrapped text and ran past the card. Column 1 now takes
        # all spare width, and the value labels use an Ignored horizontal
        # size policy so wordWrap actually wraps inside the panel instead
        # of sizing to the full unwrapped string.
        self.det_grid.setColumnStretch(0, 0)
        self.det_grid.setColumnStretch(1, 1)
        self.det_fields: dict[str, QLabel] = {}
        for i, key in enumerate(["Chaos", "Signal", "Keep", "24h volume", "Liquidity", "Forecast 24h", "7 days", "poe2scout", "Sell for goal", "Where to get"]):
            k = subtle(key, wrap=False)
            v = QLabel("—")
            v.setWordWrap(True)
            v.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.det_grid.addWidget(k, i, 0, Qt.AlignTop)
            self.det_grid.addWidget(v, i, 1)
            self.det_fields[key] = v
        bl.addLayout(self.det_grid)
        chart_row = QHBoxLayout()
        chart_row.addWidget(subtle("History", wrap=False))
        self.det_range = QComboBox()
        self.det_range.addItems(["7 days", "30 days", "All history"])
        self.det_range.currentTextChanged.connect(self._on_detail_range_changed)
        chart_row.addWidget(self.det_range)
        chart_row.addStretch()
        bl.addLayout(chart_row)
        self.det_chart = PriceChart()
        # 0.3.3: inside the scroll area the chart's sizeHint (~480px) is
        # no longer clamped by the splitter, so it ballooned and pushed
        # the buttons ~500px further down the scroll. Cap it; the panel
        # scrolls anyway, and 260px is plenty for a 7-day sparkline chart.
        self.det_chart.setMaximumHeight(260)
        bl.addWidget(self.det_chart, stretch=1)
        self.det_indicators = subtle("")
        bl.addWidget(self.det_indicators)
        # 0.8.0: the three buttons side by side are 327px at minimum
        # (Spectral 15px + gold-button padding) — wider than the panel
        # at 1000x600, so the panel body grew past its viewport and the
        # Keep value clipped at the right edge. The hero card has one
        # full-width gold primary; Watch and Copy share the row below.
        b_add = QPushButton("Add to stash")
        b_add.clicked.connect(self._add_selected_to_stash)
        bl.addWidget(b_add)
        btns = QHBoxLayout()
        b_watch = ghost("Watch")
        b_watch.clicked.connect(lambda: self._watch_item(self.selected_item))
        b_copy = ghost("Copy")
        b_copy.clicked.connect(lambda: self.selected_item and QGuiApplication.clipboard().setText(self.selected_item.name))
        for b in (b_watch, b_copy):
            btns.addWidget(b)
        bl.addLayout(btns)
        self.det_scroll = QScrollArea()
        self.det_scroll.setWidget(det_body)
        self.det_scroll.setWidgetResizable(True)
        self.det_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.det_scroll.setFrameShape(QFrame.NoFrame)
        # Selector-scoped: a bare "background: transparent" here would
        # cascade to every child and wipe the gold "Add to stash" button
        # (and the History combo) — it rendered as disabled-looking.
        self.det_scroll.setStyleSheet("QScrollArea { background: transparent; }")
        d.addWidget(self.det_scroll)

        # The detail panel used to be fixed at 360px minimum with a
        # 1030/380 split, squeezing the table with no way to reclaim room.
        # It is now in a collapsible splitter the user can drag, plus the
        # "Details" checkbox in the bar above hides it entirely.
        self.adv_detail = detail
        split = QSplitter(Qt.Horizontal)
        split.addWidget(self.adv_view)
        split.addWidget(detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        split.setHandleWidth(6)
        split.setCollapsible(1, True)
        split.setSizes([900, 340])
        self.adv_split = split
        lay.addWidget(split, stretch=1)

        # 0.7.0: Movers — the 5 biggest 24h risers and fallers among
        # genuinely liquid items (see liquid_movers), as a compact grid:
        # one row of risers, one of fallers, five cells across. The old
        # two-column list of five lines each needed 240px and squeezed
        # the table to nothing at 1000x600; the grid needs ~130px and the
        # table keeps its room at both window sizes.
        movers, m = card(margins=(16, 10, 16, 10))
        mhead = QHBoxLayout()
        mhead.addWidget(section("Movers — liquid items, 24h change"))
        mhead.addStretch()
        self.movers_trend_icon = QLabel()
        self.movers_trend_icon.setFixedSize(20, 20)
        mhead.addWidget(self.movers_trend_icon)
        self.movers_trend = subtle("", wrap=False)
        mhead.addWidget(self.movers_trend)
        m.addLayout(mhead)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        grid.addWidget(subtle("Rising", wrap=False), 0, 0)
        grid.addWidget(subtle("Falling", wrap=False), 1, 0)
        # Each mover cell is an orb icon next to its name/price text,
        # using the same icon cache as the Advisor table.
        self.movers_rising: list[tuple[QLabel, QLabel]] = []
        self.movers_falling: list[tuple[QLabel, QLabel]] = []
        self._movers_items: tuple[list, list] = ([], [])
        for i in range(5):
            for row, lst in ((0, self.movers_rising), (1, self.movers_falling)):
                cell = QWidget()
                cell_lay = QHBoxLayout(cell)
                cell_lay.setContentsMargins(0, 0, 0, 0)
                cell_lay.setSpacing(6)
                icon = QLabel()
                icon.setFixedSize(24, 24)
                text = QLabel("—")
                text.setObjectName("Small")
                text.setWordWrap(True)
                cell_lay.addWidget(icon)
                cell_lay.addWidget(text, stretch=1)
                grid.addWidget(cell, row, i + 1)
                lst.append((icon, text))
        for c in range(1, 6):
            grid.setColumnStretch(c, 1)
        m.addLayout(grid)
        lay.addWidget(movers)

        # 0.9.0: Hot items — the volume-spike data the model already
        # computes (today's volume / the item's median daily volume),
        # surfaced as a list instead of hiding in the diagnostics: the
        # spike multiple, the 24h direction, and whether the forecast
        # was halved for it. Only real volume data, top 5 by spike.
        hot, h = card(margins=(16, 10, 16, 10))
        h.addWidget(section("Hot — trading at ≥2× usual volume"))
        self.hot_empty = subtle("No item is trading at 2× its usual volume right now.")
        h.addWidget(self.hot_empty)
        self.hot_rows: list[tuple[QWidget, QLabel, QLabel]] = []
        for _ in range(5):
            cell = QWidget()
            cell_lay = QHBoxLayout(cell)
            cell_lay.setContentsMargins(0, 0, 0, 0)
            cell_lay.setSpacing(6)
            icon = QLabel()
            icon.setFixedSize(24, 24)
            text = QLabel("—")
            text.setObjectName("Small")
            text.setWordWrap(True)
            cell_lay.addWidget(icon)
            cell_lay.addWidget(text, stretch=1)
            h.addWidget(cell)
            self.hot_rows.append((cell, icon, text))
        lay.addWidget(hot)

        self.adv_cat.currentTextChanged.connect(self._on_adv_filter_changed)
        self.adv_search.textChanged.connect(self._on_adv_filter_changed)
        self.adv_liquid.toggled.connect(self._on_adv_filter_changed)
        self.adv_keep_only.toggled.connect(self._on_adv_filter_changed)
        return w

    # ------------------------------------------------------------------ stash
    def _build_stash_tab(self) -> QWidget:
        # 0.7.0: the tab scrolls. The sell-plan card needs ~410px of
        # content; at 1000x600 the tab has 327px, and the plain layout
        # squeezed the Export/Sold/Undo buttons to 25px. Inside a scroll
        # area the content keeps its natural height; the tables keep a
        # minimum height and scroll internally.
        w = QWidget()
        outer = QVBoxLayout(w)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        body = QWidget()
        lay = QHBoxLayout(body)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        left, l = card()
        lh = QHBoxLayout()
        lh.addWidget(section("What you own"))
        lh.addStretch()
        b_suggest = ghost("Suggest Keep")
        b_suggest.setToolTip("Set sensible crafting reserves (Whetstones, Scraps, Artificer's, etc.)")
        b_suggest.clicked.connect(self._suggest_keep)
        b_reset_k = ghost("Reset Keep")
        b_reset_k.clicked.connect(self._reset_keep)
        lh.addWidget(b_suggest)
        lh.addWidget(b_reset_k)
        l.addLayout(lh)
        l.addWidget(subtle("Add what's in your stash. “Keep” protects items you need for your build. "
                           "Tip: Ctrl+C an item in-game and add it from the Price Check tab."))
        self.stash_filter = QLineEdit()
        self.stash_filter.setPlaceholderText("Filter stash…")
        self.stash_filter.setClearButtonEnabled(True)
        self.stash_filter.textChanged.connect(self._filter_stash)
        l.addWidget(self.stash_filter)
        add = QHBoxLayout()
        self.stash_item = QComboBox()
        self.stash_item.setEditable(True)
        self.stash_item.setInsertPolicy(QComboBox.NoInsert)
        self.stash_item.lineEdit().setPlaceholderText("Start typing an item name…")
        self.stash_qty = QSpinBox()
        self.stash_qty.setRange(1, 100000)
        b = QPushButton("Add")
        b.clicked.connect(self._stash_add_clicked)
        self.stash_item.lineEdit().returnPressed.connect(self._stash_add_clicked)
        add.addWidget(self.stash_item, stretch=1)
        add.addWidget(subtle("Qty", wrap=False))
        add.addWidget(self.stash_qty)
        add.addWidget(b)
        l.addLayout(add)

        self.stash_table = QTableWidget(0, 7)
        self.stash_table.setHorizontalHeaderLabels(["Item", "Qty", "Keep", "Each (Ex)", "Total (Ex)", "Forecast", ""])
        self.stash_table.verticalHeader().setVisible(False)
        self.stash_table.verticalHeader().setDefaultSectionSize(36)
        self.stash_table.setAlternatingRowColors(True)
        self.stash_table.setShowGrid(False)
        self.stash_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.stash_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        sh = self.stash_table.horizontalHeader()
        sh.setSectionResizeMode(0, QHeaderView.Stretch)
        make_widget_table_resizable(self.stash_table, self.settings, "stash", fixed_cols={6: 46})
        self.stash_table.setMinimumHeight(200)
        # Sorting (0.3.2): the Advisor/Flip/Buy lists sort, the stash list
        # did not — clicking a header did nothing. Sort the entries and
        # re-render; never QTableWidget.sortItems(), which moves cell
        # widgets (Qty/Keep spinboxes) away from their rows.
        # 0.9.1: make_widget_table_resizable swaps in the grip header,
        # which deletes the old one — re-fetch it before using it.
        sh = self.stash_table.horizontalHeader()
        sh.setSortIndicatorShown(True)
        sh.sectionClicked.connect(self._on_stash_sort)
        set_empty_hint(self.stash_table, "Your stash is empty.\nAdd items above, or Ctrl+C them in-game.")
        l.addWidget(self.stash_table, stretch=1)
        lay.addWidget(left, stretch=3)

        right, r = card()
        r.addWidget(section("Sell plan"))
        sums = QHBoxLayout()
        self.k_hold = KpiCard("Stash value")
        self.k_sell = KpiCard("Sellable")
        self.k_prot = KpiCard("Kept for build")
        for k in (self.k_hold, self.k_sell, self.k_prot):
            sums.addWidget(k)
        r.addLayout(sums)
        self.plan_title = subtle("")
        r.addWidget(self.plan_title)
        self.plan_model = RowModel([
            Col("step", "#", "num"),
            Col("qty", "Sell", "num", lambda v: f"{v}×"),
            Col("name", "Item", "name"),
            Col("ex", "Exalts", "num", fmt_ex),
            Col("why", "Why this order"),
        ], self.icons)
        self.plan_view, _ = make_view(self.plan_model, stretch_col=4, sortable=False,
                                      settings=self.settings, widths_key="plan")
        self.plan_view.setMinimumHeight(180)
        set_empty_hint(self.plan_view, "Add sellable items to your stash to get a sell plan.")
        # 0.5.0: double-click a step to log it as sold (same as Sold below).
        self.plan_view.doubleClicked.connect(lambda _idx: self._sold_clicked())
        r.addWidget(self.plan_view, stretch=1)
        r.addWidget(subtle("Double-click a step, or select it and press Sold, to log it as sold. "
                           "Sold units leave the stash and the step drops out of the plan."))
        self.plan_result = QLabel("")
        self.plan_result.setWordWrap(True)
        self.plan_result.setTextFormat(Qt.RichText)
        r.addWidget(self.plan_result)
        self.nw_label = subtle("")
        r.addWidget(self.nw_label)
        self.nw_hist_label = subtle("")
        r.addWidget(self.nw_hist_label)
        # 0.8.0: the five buttons in one row were 914px at minimum
        # (Cinzel 15px + gold-button padding), so the Sell Plan card
        # needed ~998px and the tab scrolled horizontally at 1280x760
        # — on main it fit. Two rows, and the export labels drop the
        # "(CSV/JSON)" the save dialog already shows.
        exp_row = QHBoxLayout()
        b_exp_stash = ghost("Export stash")
        b_exp_stash.clicked.connect(self._export_stash)
        b_exp_plan = ghost("Export sell plan")
        b_exp_plan.clicked.connect(self._export_sell_plan)
        exp_row.addWidget(b_exp_stash)
        exp_row.addWidget(b_exp_plan)
        exp_row.addStretch()
        r.addLayout(exp_row)
        act_row = QHBoxLayout()
        # 0.4.0: one click to log a sale from the plan — pre-filled in the
        # Profit tab, still confirmed by the user before anything is logged.
        b_log_sale = QPushButton("Log sale")
        b_log_sale.setToolTip("Open the Profit tab with the first sell-plan step pre-filled")
        b_log_sale.clicked.connect(lambda: self._log_sale_from_plan())
        # 0.5.0: one-click Sold — logs the selected step (or the first
        # step when nothing is selected) after one confirmation dialog.
        b_sold = QPushButton("Sold")
        b_sold.setToolTip("Log the selected sell-plan step as sold (double-click a step works too)")
        b_sold.clicked.connect(lambda: self._sold_clicked())
        b_undo = ghost("Undo last sale")
        b_undo.setToolTip("Remove the last sale logged from the plan and put its units back in the stash")
        b_undo.clicked.connect(self._undo_last_sale)
        act_row.addWidget(b_log_sale)
        act_row.addWidget(b_sold)
        act_row.addWidget(b_undo)
        act_row.addStretch()
        r.addLayout(act_row)
        lay.addWidget(right, stretch=2)
        return w

    # ------------------------------------------------------------------ flips
    def _build_flips_tab(self) -> QWidget:
        # 0.9.0: the tab scrolls now — the chains card below the recipes
        # table needs ~600px, and at 1000x600 the plain layout would
        # have squeezed the recipes table to nothing. Same pattern as
        # the stash tab: the table keeps a minimum height and the tab
        # scrolls.
        w = QWidget()
        outer = QVBoxLayout(w)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(10, 10, 10, 10)
        bar = QHBoxLayout()
        bar.addWidget(subtle(
            "Profitable conversions found in current prices. Shards: 10 auto-combine into an orb. "
            "Runes: 3 → next tier at the Reforging Bench. Essences / Soul Cores are gambles (median outcome). "
            + GOLD_FEE_NOTE), stretch=1)
        bar.addSpacing(12)
        bar.addWidget(subtle("Min profit", wrap=False))
        self.flip_min = QDoubleSpinBox()
        self.flip_min.setRange(0, 1000)
        self.flip_min.setValue(0.5)
        self.flip_min.setSuffix(" Ex")
        self.flip_min.valueChanged.connect(self.refresh_flips)
        bar.addWidget(self.flip_min)
        lay.addLayout(bar)
        self.flip_model = RowModel([
            Col("kind", "Type"),
            Col("inputs", "Buy / use", "name"),
            Col("output", "Get"),
            Col("cost", "Cost", "num", fmt_ex),
            Col("rev", "Value", "num", fmt_ex),
            Col("profit", "Profit", "num", lambda v: f"+{fmt_ex(v)}", lambda v: GREEN),
            Col("roi", "ROI", "num", lambda v: f"{v:.0f}%"),
            Col("spread", "Spread", "num", lambda v: f"{v:.0f}%", tooltip="Profit as % of cost — same as ROI for recipes"),
            Col("per_hr", "Per hour (est)", "num", lambda v: "—" if v is None else f"+{fmt_ex(v)}",
                tooltip="Estimated Ex/hour if you repeated the flip all day at today's volume — blank when volume is too thin to estimate"),
            Col("gold", "~Gold", "num", lambda v: f"{v:,}", tooltip="Estimated Currency Exchange Gold fee (not from API, not deducted from profit)"),
            Col("liq", "Liquidity", "num", lambda v: f"{v:.0f}", liq_color),
            Col("conf", "Confidence", "badge"),
        ], self.icons)
        self.flip_view, _ = make_view(self.flip_model, badge_cols=(11,), stretch_col=2,
                                      fixed_widths={7: 64, 8: 112, 9: 76, 10: 82},
                                      settings=self.settings, widths_key="flip")
        self.flip_view.setMinimumHeight(300)
        self.flip_view.setColumnWidth(11, 190)
        set_empty_hint(self.flip_view, "No profitable conversions right now.")
        lay.addWidget(self.flip_view, stretch=1)
        self.flip_empty = subtle("")
        lay.addWidget(self.flip_empty)
        exp_row = QHBoxLayout()
        b_exp = ghost("Export flips (CSV/JSON)")
        b_exp.clicked.connect(self._export_flips)
        exp_row.addWidget(b_exp)
        exp_row.addStretch()
        lay.addLayout(exp_row)

        # 0.9.0: Currency chains — multi-hop loops. The live table prices
        # every 2–4 hop loop over the liquid currencies at poe.ninja
        # mid-prices; the tester prices a loop at rates the user read
        # in the exchange window. See domain/chains.py for why a loop
        # priced at mids can never show a profit.
        chains, cl = card()
        cl.addWidget(section("Currency chains — multi-hop loops"))
        cl.addWidget(subtle(
            "Live rates are poe.ninja mid-prices. Every row is priced per 1 unit of its start "
            "currency — that is why every In reads \"1 Chaos Orb\" or \"1 Divine Orb\", not a "
            "trade size. A loop priced at mids always closes at zero, so rows differ only in "
            "the gold fee and the biggest size the volumes support. One best loop per start "
            "currency is shown, biggest size first. To find a loop that pays, test one below "
            "with rates you read in the exchange window. Gold fees are estimates, shown not "
            "deducted."))
        self.chain_verdict = subtle("")
        cl.addWidget(self.chain_verdict)
        self.chain_model = RowModel([
            Col("loop", "Loop"),
            Col("inn", "In (1 unit)", "text", None,
                tooltip="Amount in, per 1 unit of the start currency — a unit price, not a trade size"),
            Col("out", "Out (1 unit)", "text", None,
                tooltip="Amount out, per 1 unit of the start currency — a unit price, not a trade size"),
            Col("gross", "Gross", "num", lambda v: f"{v:+.1f}%",
                lambda v: GREEN if v > 0 else None),
            Col("gold", "~Gold", "num", lambda v: f"{v:,}"),
            Col("max", "Max", "num", lambda v: f"{v:,.0f}" if v else "—",
                tooltip="Largest starting amount the daily volumes support, in units of the start currency — limited by the thinnest leg"),
            Col("verdict", "Verdict", "text", None,
                lambda v: GREEN if v == "Pays" else RED),
        ])
        self.chain_view, _ = make_view(self.chain_model, stretch_col=0,
                                       settings=self.settings, widths_key="chain",
                                       fit_headers=True, stretch_floor=True)
        self.chain_view.setMinimumHeight(310)
        set_empty_hint(self.chain_view, "No liquid currency loops to evaluate.")
        cl.addWidget(self.chain_view)
        cl.addWidget(section("Test a loop with rates you read in-game"))
        cl.addWidget(subtle(
            "Enter what the exchange window shows for each leg, as units of the target you get "
            "for 1 unit of the source (16 Ex per 1 Chaos, 1.9 Regal per 1 Ex, 0.056 Chaos per "
            "1 Regal at 18 Regal per Chaos). The loop is priced at your rates, not at mids."))
        form = QGridLayout()
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(8)
        form.addWidget(subtle("Start", wrap=False), 0, 0)
        self.chain_start = QComboBox()
        self.chain_start.currentTextChanged.connect(self._update_chain_labels)
        form.addWidget(self.chain_start, 0, 1)
        form.addWidget(subtle("Amount", wrap=False), 0, 2)
        self.chain_amount = QDoubleSpinBox()
        self.chain_amount.setRange(0.01, 1000000)
        self.chain_amount.setValue(1.0)
        self.chain_amount.setDecimals(2)
        form.addWidget(self.chain_amount, 0, 3)
        self.chain_hops: list[QComboBox] = []
        self.chain_rates: list[QDoubleSpinBox] = []
        self.chain_units: list[QLabel] = []
        for i, default_rate in enumerate((16.0, 1.9, 1.0 / 18.0)):
            hop = QComboBox()
            hop.currentTextChanged.connect(self._update_chain_labels)
            rate = QDoubleSpinBox()
            rate.setRange(0.0001, 100000)
            rate.setDecimals(4)
            rate.setValue(default_rate)
            unit = QLabel("")
            self.chain_hops.append(hop)
            self.chain_rates.append(rate)
            self.chain_units.append(unit)
            form.addWidget(subtle(f"Hop {i + 1} →", wrap=False), i + 1, 0)
            form.addWidget(hop, i + 1, 1)
            form.addWidget(rate, i + 1, 2)
            form.addWidget(unit, i + 1, 3)
        form.addWidget(subtle("Hop 3 returns to the start currency.", wrap=False), 4, 0, 1, 4)
        cl.addLayout(form)
        b_eval = QPushButton("Evaluate loop")
        b_eval.clicked.connect(self._evaluate_chain_form)
        cl.addWidget(b_eval)
        self.chain_test_result = subtle("")
        cl.addWidget(self.chain_test_result)
        lay.addWidget(chains)

        scroll.setWidget(body)
        outer.addWidget(scroll)
        return w

    # -------------------------------------------------------------- watchlist
    def _build_watch_tab(self) -> QWidget:
        # 0.7.0: the tab scrolls — at 1000x600 the alert form, watch
        # table and history card together are taller than the tab, and
        # the plain layout squeezed the Add alert button to 13px.
        w = QWidget()
        outer = QVBoxLayout(w)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(10, 10, 10, 10)
        scroll.setWidget(body)
        outer.addWidget(scroll)
        c, cl = card()
        cl.addWidget(section("Price alerts"))
        cl.addWidget(subtle("You get a desktop notification when a price crosses your threshold "
                            "(checked on every refresh, and hourly by the background collector if installed). "
                            "Each alert fires at most once every 6 hours. "
                            "Alerts are in-app only — no Discord or webhook messages are sent."))
        row = QHBoxLayout()
        self.watch_item = QComboBox()
        self.watch_item.setEditable(True)
        self.watch_item.setInsertPolicy(QComboBox.NoInsert)
        self.watch_item.lineEdit().setPlaceholderText("Item…")
        self.watch_kind = QComboBox()
        self.watch_kind.addItems(["Price", "24h change %"])
        self.watch_kind.currentTextChanged.connect(self._on_watch_kind_changed)
        self.watch_dir = QComboBox()
        self.watch_dir.addItems(["rises above", "drops below"])
        self.watch_thr = QDoubleSpinBox()
        self.watch_thr.setRange(0.01, 1_000_000)
        self.watch_thr.setDecimals(2)
        self.watch_thr.setSuffix(" Ex")
        self.watch_item.currentTextChanged.connect(self._prefill_watch_threshold)
        b = QPushButton("Add alert")
        b.clicked.connect(self._watch_add_clicked)
        row.addWidget(self.watch_item, stretch=1)
        row.addWidget(self.watch_kind)
        row.addWidget(self.watch_dir)
        row.addWidget(self.watch_thr)
        row.addWidget(b)
        cl.addLayout(row)
        self.watch_filter = QLineEdit()
        self.watch_filter.setPlaceholderText("Filter alerts…")
        self.watch_filter.setClearButtonEnabled(True)
        self.watch_filter.textChanged.connect(lambda t: self._filter_table(self.watch_table, t))
        cl.addWidget(self.watch_filter)
        lay.addWidget(c)
        self.watch_table = QTableWidget(0, 6)
        self.watch_table.setHorizontalHeaderLabels(["Item", "Condition", "Now (Ex)", "Status", "On", ""])
        self.watch_table.verticalHeader().setVisible(False)
        self.watch_table.verticalHeader().setDefaultSectionSize(36)
        self.watch_table.setShowGrid(False)
        self.watch_table.setAlternatingRowColors(True)
        self.watch_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.watch_table.setSelectionMode(QAbstractItemView.NoSelection)
        wh = self.watch_table.horizontalHeader()
        wh.setSectionResizeMode(0, QHeaderView.Stretch)
        make_widget_table_resizable(self.watch_table, self.settings, "watch", fixed_cols={5: 46})
        set_empty_hint(self.watch_table, "No price alerts yet.\nPick an item above and set a threshold.")
        self.watch_table.setMinimumHeight(160)
        lay.addWidget(self.watch_table, stretch=1)
        hist_card, hl = card()
        hh = QHBoxLayout()
        hh.addWidget(section("Alert history"))
        hh.addStretch()
        b_clear_hist = ghost("Clear history")
        b_clear_hist.clicked.connect(lambda: (self.db.clear_alert_history(self.league), self.refresh_alert_history()))
        hh.addWidget(b_clear_hist)
        hl.addLayout(hh)
        self.alert_hist_model = RowModel([
            Col("time", "When"),
            Col("name", "Item", "name"),
            Col("cond", "Condition"),
            Col("price", "Price then (Ex)", "num", fmt_ex),
        ], self.icons)
        v, _ = make_view(self.alert_hist_model, sortable=False,
                      settings=self.settings, widths_key="alerts")
        set_empty_hint(v, "No alerts have fired yet.")
        v.setMinimumHeight(140)
        hl.addWidget(v, stretch=1)
        lay.addWidget(hist_card, stretch=1)
        return w

    def refresh_alert_history(self) -> None:
        if not hasattr(self, "alert_hist_model"):
            return
        rows = []
        for a in self.db.get_alert_history(self.league):
            when = datetime.datetime.fromtimestamp(a.triggered_at).strftime("%Y-%m-%d %H:%M")
            if a.kind == "change":
                cond = f"{'≥' if a.direction == 'above' else '≤'} {a.pct:g}% in 24h"
            else:
                cond = f"{'≥' if a.direction == 'above' else '≤'} {a.threshold_ex:g} Ex"
            rows.append({"time": when, "name": a.name, "cond": cond, "price": a.price_ex,
                         "_icon": (self.by_id.get(a.item_id).image_url if self.by_id.get(a.item_id) else "")})
        self.alert_hist_model.set_rows(rows)

    # ------------------------------------------------------------ buy & plan
    def _build_buy_tab(self) -> QWidget:
        # 0.7.0: the tab scrolls, same as Watchlist — at 1000x600 the two
        # cards together are taller than the tab and the Add button was
        # squeezed to 33px.
        w = QWidget()
        outer = QVBoxLayout(w)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        body = QWidget()
        lay = QHBoxLayout(body)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        left, l = card()
        l.addWidget(section("BUY DIP screener (Currency Exchange)"))
        l.addWidget(subtle("High-liquidity items trading below their 7-day median price. Double-click a row to add it to your Shopping List."))
        bar = QHBoxLayout()
        self.buy_cat = QComboBox()
        self.buy_cat.addItems(["All"] + EXCHANGE_CATEGORIES)
        self.buy_search = QLineEdit()
        self.buy_search.setPlaceholderText("Filter item…")
        self.buy_search.setClearButtonEnabled(True)
        self.buy_liq = QSpinBox()
        self.buy_liq.setRange(0, 100)
        self.buy_liq.setValue(25)
        self.buy_liq.setPrefix("Liq ≥ ")
        bar.addWidget(self.buy_cat)
        bar.addWidget(self.buy_search, stretch=1)
        bar.addWidget(self.buy_liq)
        l.addLayout(bar)
        self.buy_model = RowModel([
            Col("name", "Item", "name"),
            Col("verdict", "Verdict", "badge"),
            Col("ex", "Now (Ex)", "num", fmt_ex),
            Col("avg", "7d Med", "num", fmt_ex),
            Col("vs_avg", "vs 7d Med", "num", fmt_pct, lambda v: GREEN if v is not None and v <= -5 else (RED if v is not None and v >= 12 else None)),
            Col("vs_high", "vs 7d High", "num", fmt_pct),
            Col("liq", "Liq", "num", lambda v: f"{v:.0f}", liq_color),
        ], self.icons)
        self.buy_view, self.buy_proxy = make_view(self.buy_model, badge_cols=(1,), stretch_col=0,
                                                  settings=self.settings, widths_key="buy",
                                                  fit_headers=True, stretch_floor=True)
        self.buy_view.setMinimumHeight(200)
        set_empty_hint(self.buy_view, "No liquid items are trading below their 7-day median.")
        self.buy_view.sortByColumn(4, Qt.AscendingOrder)
        self.buy_view.doubleClicked.connect(self._buy_double_clicked)
        l.addWidget(self.buy_view, stretch=1)
        lay.addWidget(left, stretch=3)

        right, r = card()
        r.addWidget(section("Shopping list → Sell plan"))
        r.addWidget(subtle("Add items you want to buy. Send the total straight to your Goal & Sell Plan."))
        add = QHBoxLayout()
        self.shop_item = QComboBox()
        self.shop_item.setEditable(True)
        self.shop_item.setInsertPolicy(QComboBox.NoInsert)
        self.shop_item.lineEdit().setPlaceholderText("Item to buy…")
        self.shop_qty = QSpinBox()
        self.shop_qty.setRange(1, 10000)
        b_add = QPushButton("Add")
        b_add.clicked.connect(self._shop_add_clicked)
        add.addWidget(self.shop_item, stretch=1)
        add.addWidget(self.shop_qty)
        add.addWidget(b_add)
        r.addLayout(add)

        self.shop_filter = QLineEdit()
        self.shop_filter.setPlaceholderText("Filter shopping list…")
        self.shop_filter.setClearButtonEnabled(True)
        self.shop_filter.textChanged.connect(lambda t: self._filter_table(self.shop_table, t))
        r.addWidget(self.shop_filter)

        self.shop_table = QTableWidget(0, 6)
        # 0.9.1: terse headers with the full meaning in tooltips — the
        # old "Total (Ex)" header clipped to "TAL (E" and "Verdict" to
        # "RDI" at the table's width, because the columns were fitted
        # to their contents ("317", "DIP") with no room for the header
        # text. The fit below is header-aware now, so the headers fit.
        self.shop_table.setHorizontalHeaderLabels(["Item", "Qty", "Total", "vs 7d", "Verdict", ""])
        self.shop_table.horizontalHeaderItem(2).setToolTip("Total cost, Exalted Orbs")
        self.shop_table.horizontalHeaderItem(3).setToolTip("Price vs its 7-day median")
        self.shop_table.horizontalHeaderItem(4).setToolTip("DIP when trading below its 7-day median")
        self.shop_table.verticalHeader().setVisible(False)
        self.shop_table.verticalHeader().setDefaultSectionSize(34)
        self.shop_table.setShowGrid(False)
        self.shop_table.setAlternatingRowColors(True)
        self.shop_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.shop_table.setSelectionMode(QAbstractItemView.NoSelection)
        sh = self.shop_table.horizontalHeader()
        sh.setSectionResizeMode(0, QHeaderView.Stretch)
        # Qty stays fixed (76px): the spinbox inside it needs a fixed home.
        make_widget_table_resizable(self.shop_table, self.settings, "shop", fixed_cols={1: 76, 5: 46},
                                    fit_headers=True, stretch_floor=True)
        set_empty_hint(self.shop_table, "Your shopping list is empty.\nDouble-click a dip on the left to add it.")
        self.shop_table.setMinimumHeight(200)
        r.addWidget(self.shop_table, stretch=1)

        sums = QHBoxLayout()
        self.k_shop_ex = KpiCard("Total cost")
        self.k_shop_ch = KpiCard("In Chaos")
        self.k_shop_dips = KpiCard("On dip")
        for k in (self.k_shop_ex, self.k_shop_ch, self.k_shop_dips):
            sums.addWidget(k)
        r.addLayout(sums)

        self.shop_send_btn = QPushButton("→ Set as Goal && Open Sell Plan")
        self.shop_send_btn.clicked.connect(self._shop_send_to_goal)
        r.addWidget(self.shop_send_btn)
        lay.addWidget(right, stretch=2)

        self.buy_cat.currentTextChanged.connect(self.refresh_buy)
        self.buy_search.textChanged.connect(self.refresh_buy)
        self.buy_liq.valueChanged.connect(self.refresh_buy)
        return w

    def refresh_buy(self, *_):
        if not self.market:
            return
        opps = find_buy_opportunities(
            self.market.items,
            self.forecaster,
            min_liquidity=float(self.buy_liq.value()),
            category_filter=self.buy_cat.currentText(),
            search=self.buy_search.text(),
        )
        rows = [
            {
                "name": o.item.name, "verdict": o.verdict, "ex": o.item.exalt_value,
                "avg": o.avg_7d_ex, "vs_avg": o.vs_avg_pct, "vs_high": o.vs_high_pct,
                "liq": o.liquidity, "_icon": o.item.image_url, "_obj": o,
                "_tip": f"7d median: {fmt_ex(o.avg_7d_ex)} Ex · 7d high: {fmt_ex(o.high_7d_ex)} Ex",
            }
            for o in opps[:150]
        ]
        bar = self.buy_view.verticalScrollBar()
        pos = bar.value() if bar is not None else 0
        if not self.buy_model.update_rows(rows, key="name"):
            self.buy_model.set_rows(rows)
        if bar is not None:
            bar.setValue(pos)

    def _buy_double_clicked(self, proxy_idx) -> None:
        opp: BuyOpportunity | None = self.buy_proxy.data(proxy_idx, OBJ_ROLE)
        if not opp:
            return
        self.db.add_to_shopping(self.league, opp.item.item_id, opp.item.name, 1)
        self.refresh_shopping()
        self.statusBar().showMessage(f"Added 1× {opp.item.name} to Shopping List")

    def _shop_add_clicked(self) -> None:
        name = self.shop_item.currentText().strip()
        it = self.by_name.get(name) or next((i for i in self.by_name.values() if i.name.lower() == name.lower()), None)
        if not it:
            self.statusBar().showMessage(f"Unknown item: {name!r} - pick one from the list")
            return
        self.db.add_to_shopping(self.league, it.item_id, it.name, self.shop_qty.value())
        self.shop_item.setEditText("")
        self.shop_qty.setValue(1)
        self.refresh_shopping()

    def refresh_shopping(self) -> None:
        entries = self.db.get_shopping_list(self.league)
        summary, rows = summarize_shopping_list(entries, self.by_id, self.forecaster)
        t = self.shop_table
        t.setUpdatesEnabled(False)
        t.clearContents()
        t.setRowCount(0)
        t.setRowCount(len(rows))
        for r, (e, opp) in enumerate(rows):
            ni = QTableWidgetItem(e.name)
            if opp:
                icon = self.icons.get(opp.item.image_url)
                if icon:
                    ni.setIcon(icon)
            t.setItem(r, 0, ni)
            qty_w = QSpinBox()
            qty_w.setRange(1, 10000)
            qty_w.setFixedWidth(70)
            qty_w.setValue(e.qty)
            qty_w.valueChanged.connect(lambda val, iid=e.item_id, nm=e.name, w=qty_w: self._shop_qty_changed(iid, nm, val, w))
            t.setCellWidget(r, 1, qty_w)
            tot = QTableWidgetItem(fmt_ex(opp.item.exalt_value * e.qty) if opp else "—")
            tot.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            t.setItem(r, 2, tot)
            vs = QTableWidgetItem(fmt_pct(opp.vs_avg_pct) if opp else "—")
            vs.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            if opp:
                vs.setForeground(QColor(GREEN if opp.vs_avg_pct <= -5 else (RED if opp.vs_avg_pct >= 12 else MUTED)))
            t.setItem(r, 3, vs)
            verd = QTableWidgetItem(opp.verdict if opp else "—")
            if opp:
                verd.setForeground(QColor(GREEN if "DIP" in opp.verdict else (RED if opp.verdict == "HIGH" else MUTED)))
            t.setItem(r, 4, verd)
            # 0.9.1: the remove button used to read "✕" (U+2715), which
            # is in neither bundled font, so it rendered as a solid red
            # block with no visible glyph. "×" (U+00D7) is in both
            # Cinzel and Spectral and reads the same. That alone was
            # not enough: the theme gives every QPushButton 16px of
            # horizontal padding and a 44px min-height, which leaves a
            # 32px-wide button zero room for its glyph — the text
            # clipped to nothing even with a present glyph. The local
            # override drops the padding and min-height for this
            # icon-only button; the Settings "Remove" button keeps the
            # normal padding.
            rm = QPushButton("×")
            rm.setAccessibleName("Remove item")
            rm.setToolTip("Remove from shopping list")
            rm.setObjectName("Danger")
            rm.setStyleSheet("padding: 0px; min-height: 0px;")
            rm.setFixedWidth(32)
            rm.clicked.connect(lambda _=False, iid=e.item_id: (self.db.delete_shopping(self.league, iid), self.refresh_shopping()))
            t.setCellWidget(r, 5, rm)
        t.setUpdatesEnabled(True)
        fit_column_widths(t, fit_headers=True, stretch_floor=True)
        self._set_shop_summary(summary, len(entries))

    def _set_shop_summary(self, summary, n_entries: int) -> None:
        self._last_shop_total_ex = summary.total_ex
        self.k_shop_ex.set(f"{fmt_ex(summary.total_ex)} Ex")
        self.k_shop_ch.set(f"{fmt_ex(summary.total_chaos)} Ch")
        self.k_shop_dips.set(f"{summary.dip_count} / {n_entries}", color=GREEN if summary.dip_count else None)
        self.shop_send_btn.setEnabled(summary.total_ex > 0)

    def _shop_qty_changed(self, item_id: str, name: str, qty: int, qty_w: QSpinBox) -> None:
        """Persist and update the row + totals in place (rebuilding would destroy the spin box being clicked)."""
        self.db.upsert_shopping(self.league, item_id, name, qty)
        it = self.by_id.get(item_id)
        t = self.shop_table
        for r in range(t.rowCount()):
            if t.cellWidget(r, 1) is qty_w and it and t.item(r, 2):
                t.item(r, 2).setText(fmt_ex(it.exalt_value * qty))
                break
        entries = self.db.get_shopping_list(self.league)
        summary, _ = summarize_shopping_list(entries, self.by_id, self.forecaster)
        self._set_shop_summary(summary, len(entries))

    def _shop_send_to_goal(self) -> None:
        total = getattr(self, "_last_shop_total_ex", 0.0)
        if total <= 0:
            return
        self.goal_curr.setCurrentText("Exalted Orb")
        self.goal_spin.setValue(max(1.0, round(total + 0.49)))
        self.tabs.setCurrentIndex(1)  # My Stash & Sell Plan
        self.statusBar().showMessage(f"Goal set to {self.goal_spin.value():.0f} Exalted Orbs from Shopping List")

    # ------------------------------------------------------------ price check
    def _build_pricecheck_tab(self) -> QWidget:
        # 0.7.0: the whole tab scrolls. Its content is taller than the
        # tab at 1280x760, and a plain VBox squeezed every widget below
        # its minimum height instead — labels cut in half, buttons
        # rendered as blank gold rectangles, the paste box squashed to
        # 9px. Inside a scroll area the content keeps its natural height
        # and the user scrolls to the exchange table and XP tracker.
        w = QWidget()
        outer = QVBoxLayout(w)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)
        scroll.setWidget(body)
        outer.addWidget(scroll)
        top = QHBoxLayout()
        top.setSpacing(10)

        left, l = card(margins=(18, 16, 18, 16))
        l.addWidget(section("In-game price check"))
        self.pc_toggle = QCheckBox("Enable Ctrl+C price check")
        self.pc_toggle.toggled.connect(self._on_pc_toggled)
        l.addWidget(self.pc_toggle)
        self.pc_autoadd = QCheckBox("Auto-add Ctrl+C items to My Stash")
        self.pc_autoadd.setChecked(self.settings.value("pc_autoadd", False, type=bool))
        self.pc_autoadd.toggled.connect(lambda on: self.settings.setValue("pc_autoadd", on))
        l.addWidget(self.pc_autoadd)
        self.pc_backend = subtle("")
        l.addWidget(self.pc_backend)
        l.addWidget(subtle("Hover an item in PoE 2 and press Ctrl+C. You get a notification with its price, "
                           "and the result appears here. Only text that looks like a PoE item is read."))
        l.addSpacing(6)
        res = QHBoxLayout()
        self.pc_icon = QLabel()
        self.pc_icon.setFixedSize(64, 64)
        self.pc_icon.hide()  # shown once there is an item to display
        names = QVBoxLayout()
        self.pc_name = QLabel("Nothing checked yet")
        self.pc_name.setObjectName("Section")
        self.pc_name.setWordWrap(True)
        self.pc_price = QLabel("")
        self.pc_price.setObjectName("Big")
        names.addWidget(self.pc_name)
        names.addWidget(self.pc_price)
        res.addWidget(self.pc_icon)
        res.addLayout(names, stretch=1)
        l.addLayout(res)
        self.pc_details = QLabel("")
        self.pc_details.setWordWrap(True)
        self.pc_details.setTextFormat(Qt.RichText)
        l.addWidget(self.pc_details)
        pb = QHBoxLayout()
        self.pc_add = QPushButton("Add to stash")
        self.pc_add.setEnabled(False)
        self.pc_add.clicked.connect(self._pc_add_to_stash)
        self.pc_watch = ghost("Watch")
        self.pc_watch.setEnabled(False)
        self.pc_watch.clicked.connect(lambda: self._watch_item(self.last_parsed_item))
        pb.addWidget(self.pc_add)
        pb.addWidget(self.pc_watch)
        pb.addStretch()
        l.addLayout(pb)
        # 0.5.3: paste item text by hand. The Ctrl+C watcher reads the
        # clipboard while the game is focused; this is the same check for
        # text copied earlier, or copied on a machine where the watcher
        # cannot see the clipboard. Nothing is read until the button is
        # pressed — the app never polls the clipboard in the background.
        l.addSpacing(6)
        l.addWidget(subtle("Or paste item text"))
        self.pc_paste = QPlainTextEdit()
        self.pc_paste.setPlaceholderText("Paste item text copied with Ctrl+C in-game…")
        self.pc_paste.setMinimumHeight(100)
        self.pc_paste.setMaximumHeight(120)
        l.addWidget(self.pc_paste)
        prow = QHBoxLayout()
        b_pc_check = QPushButton("Check pasted item")
        b_pc_check.setToolTip("Value the pasted item text against live exchange prices")
        b_pc_check.clicked.connect(self._pc_check_pasted)
        b_pc_clip = ghost("Paste from clipboard")
        b_pc_clip.clicked.connect(lambda: self.pc_paste.setPlainText(QGuiApplication.clipboard().text()))
        prow.addWidget(b_pc_check)
        prow.addWidget(b_pc_clip)
        prow.addStretch()
        l.addLayout(prow)
        l.addStretch()
        top.addWidget(left, stretch=2)

        right, r = card()
        rh = QHBoxLayout()
        rh.addWidget(section("Recent checks"))
        rh.addStretch()
        b_clear = ghost("Clear")
        b_clear.clicked.connect(lambda: (self.pc_hist_rows.clear(), self.pc_hist_model.set_rows([])))
        rh.addWidget(b_clear)
        r.addLayout(rh)
        self.pc_hist_model = RowModel([
            Col("time", "Time"),
            Col("name", "Item", "name"),
            Col("qty", "Qty", "num"),
            Col("each", "Each (Ex)", "num", fmt_ex),
            Col("total", "Total (Ex)", "num", fmt_ex),
        ], self.icons)
        self.pc_hist_rows: list[dict] = []
        v, _ = make_view(self.pc_hist_model, sortable=False,
                      settings=self.settings, widths_key="pc_hist",
                      max_widths={0: 90, 2: 60, 3: 120, 4: 120}, fit_headers=True)
        set_empty_hint(v, "Items you Ctrl+C in-game show up here.")
        # Inside the tab's scroll area a table takes its minimum height
        # and scrolls internally; without one it collapses to a sliver.
        v.setMinimumHeight(180)
        r.addWidget(v, stretch=1)
        top.addWidget(right, stretch=3)

        # 0.5.3: Currency Exchange ratios and the manual XP tracker sit
        # under the price check, in the same tab — they are the desktop
        # version of the Exiled Exchange 2 features. No in-game overlay,
        # no game-memory reading, no OCR.
        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        exch, e = card(margins=(18, 16, 18, 16))
        e.addWidget(section("Currency Exchange — best ratios"))
        e.addWidget(subtle("What one unit of each currency costs, from the live exchange data, "
                           "ranked by 24h volume. " + GOLD_FEE_NOTE))
        self.ex_anchors = subtle("")
        e.addWidget(self.ex_anchors)
        self.ex_model = RowModel([
            Col("name", "Currency", "name"),
            Col("chaos", "Chaos", "num", fmt_ex,
                tooltip="Chaos Orbs for one unit of this currency"),
            Col("ex", "Ex", "num", fmt_ex,
                tooltip="Exalted Orbs for one unit of this currency"),
            Col("div", "Div", "num", fmt_ex,
                tooltip="Divine Orbs for one unit of this currency"),
            Col("vol", "Vol (Div)", "num", fmt_ex,
                tooltip="24h traded volume in Divine Orbs"),
        ], self.icons)
        # 0.9.0: Currency is the stretch column, like Item everywhere
        # else. The headers used to spell out "Chaos each" / "Divine
        # each" / "24h volume (Div)" — 78–110px each — and with Chaos
        # each as the stretch column the fitted widths left it 25px at
        # 1000x600. The terse headers match the Advisor's "Vol"
        # and the subtitle above already says what one unit costs; the
        # full meaning lives in the tooltips.
        ev, _ = make_view(self.ex_model, stretch_col=0, sortable=False,
                       settings=self.settings, widths_key="exchange",
                       max_widths={1: 120, 2: 100, 3: 110, 4: 140}, fit_headers=True)
        set_empty_hint(ev, "Load prices to see exchange ratios.")
        ev.setMinimumHeight(220)
        e.addWidget(ev, stretch=1)
        # 0.5.3: map / fragment search. Fragments and boss keys
        # (Simulacrum, Reliquary Keys) are in the exchange data and can
        # be priced; Waystones and maps are not in the data at all, so a
        # Waystone search says so instead of returning a made-up price.
        mrow = QHBoxLayout()
        self.map_search = QLineEdit()
        self.map_search.setPlaceholderText("Search maps & fragments… (e.g. Simulacrum, Waystone)")
        self.map_search.setClearButtonEnabled(True)
        self.map_search.textChanged.connect(self._on_map_search)
        mrow.addWidget(subtle("Map search", wrap=False))
        mrow.addWidget(self.map_search, stretch=1)
        e.addLayout(mrow)
        self.map_result = subtle("")
        e.addWidget(self.map_result)
        bottom.addWidget(exch, stretch=3)

        xp, x = card(margins=(18, 16, 18, 16))
        x.addWidget(section("XP tracker (manual)"))
        x.addWidget(subtle("Type your level and XP % as shown in-game. The app never reads "
                           "the game, so it cannot track XP on its own — with two or more "
                           "entries it shows how fast you are levelling."))
        xrow = QHBoxLayout()
        self.xp_level = QSpinBox()
        self.xp_level.setRange(1, 100)
        self.xp_level.setValue(1)
        self.xp_pct = QDoubleSpinBox()
        self.xp_pct.setRange(0.0, 99.9)
        self.xp_pct.setDecimals(1)
        self.xp_pct.setSuffix(" %")
        b_xp = QPushButton("Log XP")
        b_xp.setToolTip("Record your current level and XP %")
        b_xp.clicked.connect(self._xp_log_clicked)
        xrow.addWidget(subtle("Level", wrap=False))
        xrow.addWidget(self.xp_level)
        xrow.addWidget(subtle("XP", wrap=False))
        xrow.addWidget(self.xp_pct)
        xrow.addWidget(b_xp)
        xrow.addStretch()
        x.addLayout(xrow)
        self.xp_summary = subtle("")
        x.addWidget(self.xp_summary)
        self._xp_entries: list[XpEntry] = self._load_xp_entries()
        self._refresh_xp_summary()
        bottom.addWidget(xp, stretch=2)

        lay.addLayout(top, stretch=1)
        lay.addLayout(bottom, stretch=1)
        return w

    def refresh_exchange(self, *_):
        """Fill the Currency Exchange table from the loaded market data."""
        if not hasattr(self, "ex_model") or not self.market:
            return
        anchors, rows = exchange_ratios(self.market.items, self.market.rates)
        self.ex_anchors.setText(
            f"1 Divine = {fmt_ex(anchors['exalts_per_divine'])} Ex = "
            f"{fmt_ex(anchors['chaos_per_divine'])} Chaos · "
            f"1 Ex = {fmt_ex(anchors['exalts_per_chaos'])} Chaos")
        self.ex_model.set_rows([
            {"name": r.name, "chaos": r.chaos_each, "ex": r.ex_each,
             "div": r.divine_each, "vol": r.volume_divine, "_obj": r}
            for r in rows
        ])

    def _on_map_search(self, text: str) -> None:
        """Price a map/fragment name from the fetched exchange items."""
        if not self.market:
            self.map_result.setText("Load prices first.")
            return
        hits = search_maps(self.market.items, text)
        if not text.strip():
            self.map_result.setText("")
        elif hits:
            first = hits[0]
            extra = f" (+{len(hits) - 1} more)" if len(hits) > 1 else ""
            self.map_result.setText(
                f"{first.name}: {fmt_ex(first.exalt_value)} Ex each "
                f"({fmt_ex(first.chaos_value)} Chaos){extra}")
        elif "waystone" in text.lower() or "map" in text.lower():
            self.map_result.setText(
                "Waystones and maps are not traded on the Currency Exchange — "
                "poe.ninja exchange data has no map prices. Use the official trade site.")
        else:
            self.map_result.setText("No exchange item matches that name.")

    def _load_xp_entries(self) -> list[XpEntry]:
        try:
            raw = json.loads(self.settings.value("xp_entries", "[]"))
            return [XpEntry(int(e[0]), float(e[1]), float(e[2])) for e in raw
                    if isinstance(e, list) and len(e) == 3]
        except (TypeError, ValueError):
            return []

    def _save_xp_entries(self) -> None:
        self.settings.setValue("xp_entries", json.dumps(
            [[e.level, e.xp_pct, e.at] for e in self._xp_entries]))

    def _refresh_xp_summary(self) -> None:
        s = xp_summary(self._xp_entries)
        if s is None:
            self.xp_summary.setText(
                "Log your level and XP % twice, at different times, to see your levelling rate.")
        else:
            rate = f"{s.levels_per_hour:.2f} levels/hour" if s.levels_per_hour is not None else "—"
            self.xp_summary.setText(
                f"{s.levels_gained:.2f} levels gained over {s.hours:.1f}h "
                f"({s.entries} entries) — {rate}.")

    def _xp_log_clicked(self) -> None:
        err = validate_entry(self.xp_level.value(), self.xp_pct.value())
        if err:
            self.statusBar().showMessage(err)
            return
        self._xp_entries.append(XpEntry(self.xp_level.value(), self.xp_pct.value(), time.time()))
        self._save_xp_entries()
        self._refresh_xp_summary()
        self.statusBar().showMessage(
            f"Logged level {self.xp_level.value()} at {self.xp_pct.value():.1f}% XP")

    # ------------------------------------------------------------ profit (0.4.0)
    def _build_profit_tab(self) -> QWidget:
        """Realised-profit ledger: sales you actually made, not paper value.

        Profit is only shown where the cost is known; a sale with unknown
        cost contributes revenue but its profit cell is blank, never 0.
        Cost 0 means "farmed for free" (known); unknown cost is a checkbox.
        """
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)
        sums = QHBoxLayout()
        self.k_profit = KpiCard("Realised profit")
        self.k_revenue = KpiCard("Revenue")
        self.k_sales = KpiCard("Sales logged")
        for k in (self.k_profit, self.k_revenue, self.k_sales):
            sums.addWidget(k)
        lay.addLayout(sums)
        self.profit_note = subtle("")
        lay.addWidget(self.profit_note)

        left, l = card()
        l.addWidget(section("Log a sale"))
        l.addWidget(subtle("Record what you sold it for. Cost is what you paid. "
                           "Leave “Cost unknown” ticked if you farmed it and don't know, "
                           "or set cost to 0 if it was free."))
        # Two rows: one row squeezed every field until the text elided
        # to dots at ~1000px window width. Row 1 is the money, row 2 is
        # date + notes + the button.
        form = QHBoxLayout()
        self.sale_item = QComboBox()
        self.sale_item.setEditable(True)
        self.sale_item.setInsertPolicy(QComboBox.NoInsert)
        self.sale_item.lineEdit().setPlaceholderText("Item sold…")
        self.sale_qty = QSpinBox()
        self.sale_qty.setRange(1, 100000)
        self.sale_qty.setValue(1)
        self.sale_price = QDoubleSpinBox()
        self.sale_price.setRange(0, 1000000)
        self.sale_price.setDecimals(2)
        self.sale_price.setSuffix(" Ex each")
        self.sale_cost = QDoubleSpinBox()
        self.sale_cost.setRange(0, 1000000)
        self.sale_cost.setDecimals(2)
        self.sale_cost.setSuffix(" Ex each")
        self.sale_cost_unknown = QCheckBox("Cost unknown")
        self.sale_cost_unknown.setChecked(True)
        self.sale_cost_unknown.toggled.connect(lambda on: self.sale_cost.setEnabled(not on))
        self.sale_cost.setEnabled(False)
        form.addWidget(self.sale_item, stretch=2)
        form.addWidget(subtle("Qty", wrap=False))
        form.addWidget(self.sale_qty)
        form.addWidget(subtle("Sold at", wrap=False))
        form.addWidget(self.sale_price)
        form.addWidget(subtle("Cost", wrap=False))
        form.addWidget(self.sale_cost)
        form.addWidget(self.sale_cost_unknown)
        l.addLayout(form)
        notes_row = QHBoxLayout()
        self.sale_when = QDateTimeEdit()
        self.sale_when.setCalendarPopup(True)
        self.sale_when.setDateTime(datetime.datetime.now())
        self.sale_when.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.sale_notes = QLineEdit()
        self.sale_notes.setPlaceholderText("Notes (optional) — e.g. “sold via Currency Exchange, buyer paid in Divine”")
        b_add_sale = QPushButton("Log sale")
        b_add_sale.clicked.connect(self._sale_add_clicked)
        notes_row.addWidget(self.sale_when)
        notes_row.addWidget(self.sale_notes, stretch=1)
        notes_row.addWidget(b_add_sale)
        l.addLayout(notes_row)
        lay.addWidget(left)

        self.ledger_model = RowModel([
            Col("date", "Date"),
            Col("name", "Item", "name"),
            Col("qty", "Qty", "num"),
            Col("price", "Sold each (Ex)", "num", fmt_ex),
            Col("cost", "Cost each (Ex)", "num", lambda v: "unknown" if v is None else fmt_ex(v)),
            Col("revenue", "Revenue (Ex)", "num", fmt_ex),
            Col("profit", "Profit (Ex)", "num", lambda v: "" if v is None else fmt_ex(v),
                lambda v: GREEN if v is not None and v > 0 else (RED if v is not None and v < 0 else None)),
            Col("notes", "Notes"),
        ], self.icons)
        self.ledger_view, _ = make_view(self.ledger_model, stretch_col=1,
                                     settings=self.settings, widths_key="ledger")
        # The Profit tab has no scroll area of its own: without a minimum
        # the table was squeezed to ~1 visible row under the Log-a-sale
        # card at 768px height. 180px shows ~5 rows; the tab still fits.
        self.ledger_view.setMinimumHeight(180)
        set_empty_hint(self.ledger_view, "No sales logged yet.\nLog a sale above, or log one from the Sell plan.")
        lay.addWidget(self.ledger_view, stretch=1)
        bottom = QHBoxLayout()
        b_del_sale = ghost("Delete selected sale")
        b_del_sale.clicked.connect(self._sale_delete_selected)
        b_undo_sale = ghost("Undo last sale")
        b_undo_sale.setToolTip("Remove the last sale logged from the plan and put its units back in the stash")
        b_undo_sale.clicked.connect(self._undo_last_sale)
        b_exp_ledger = ghost("Export ledger (CSV/JSON)")
        b_exp_ledger.clicked.connect(self._export_ledger)
        bottom.addWidget(b_del_sale)
        bottom.addWidget(b_undo_sale)
        bottom.addWidget(b_exp_ledger)
        bottom.addStretch()
        lay.addLayout(bottom)
        self.profit_by_cat = subtle("")
        self.profit_by_day = subtle("")
        self.profit_per_item = subtle("")
        lay.addWidget(self.profit_by_cat)
        lay.addWidget(self.profit_by_day)
        lay.addWidget(self.profit_per_item)
        # 0.4.0: like the Settings tab, this tab's content (KPIs + Log-a-sale
        # card + 180px table + summaries) is taller than a 768px window.
        # Without a scroll area the layout crushed the form rows to 15px
        # tall — the spinboxes' text rendered as a dotted 1px line.
        # Wrap it so the form keeps its full height and the tab scrolls.
        scroll = QScrollArea()
        scroll.setWidget(w)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        return scroll

    def _sale_add_clicked(self) -> None:
        name = self.sale_item.currentText().strip()
        it = self.by_name.get(name) or next((i for i in self.by_name.values() if i.name.lower() == name.lower()), None)
        if not it:
            self.statusBar().showMessage(f"Unknown item: {name!r} - pick one from the list")
            return
        cost = None if self.sale_cost_unknown.isChecked() else float(self.sale_cost.value())
        try:
            self.db.add_sale(self.league, it.item_id, it.name, it.category, self.sale_qty.value(),
                             float(self.sale_price.value()), cost, self.sale_notes.text().strip(),
                             sold_at=int(self.sale_when.dateTime().toSecsSinceEpoch()))
        except ValueError as exc:
            self.statusBar().showMessage(str(exc))
            return
        self.sale_notes.clear()
        self.refresh_ledger()
        self.statusBar().showMessage(f"Logged sale: {self.sale_qty.value()}× {it.name}")

    def _sale_delete_selected(self) -> None:
        idx = self.ledger_view.selectionModel().selectedRows()
        if not idx:
            self.statusBar().showMessage("Select a sale first")
            return
        # RowModel stores the payload in _obj; SortProxy forwards OBJ_ROLE.
        rec = self.ledger_view.model().data(idx[0], OBJ_ROLE)
        if rec:
            self.db.delete_sale(rec.sale_id)
            self.refresh_ledger()
            self.statusBar().showMessage(f"Deleted sale: {rec.name}")

    def refresh_ledger(self) -> None:
        if not hasattr(self, "ledger_model"):
            return
        sales = self.db.get_sales(self.league)
        summary = summarize_sales(sales)
        self.k_profit.set(f"{fmt_ex(summary.profit_ex)} Ex",
                          f"From {summary.profit_known_sales} sales with known cost")
        self.k_revenue.set(f"{fmt_ex(summary.revenue_ex)} Ex")
        self.k_sales.set(f"{summary.sales}")
        note = f"Profit is from {summary.profit_known_sales} of {summary.sales} sales with a known cost."
        if summary.unknown_cost_sales:
            note += f" {summary.unknown_cost_sales} sale(s) have unknown cost — their revenue is counted, their profit is not guessed."
        self.profit_note.setText(note)
        rows = []
        for s in sales:
            it = self.by_id.get(s.item_id)
            rows.append({"date": s.day, "name": s.name, "qty": s.qty, "price": s.price_each_ex,
                         "cost": s.cost_each_ex, "revenue": s.revenue_ex, "profit": s.profit_ex,
                         "notes": s.notes, "_icon": it.image_url if it else "", "_obj": s})
        self.ledger_model.set_rows(rows)
        by_cat = ", ".join(f"{c}: +{fmt_ex(v['profit'])} Ex" if v.get("profit_known") else f"{c}: profit unknown"
                           for c, v in sorted(summary.by_category.items(), key=lambda kv: -kv[1]["revenue"])[:5])
        self.profit_by_cat.setText(f"By category: {by_cat}" if by_cat else "")
        recent = sorted(summary.by_day.items(), reverse=True)[:7]
        by_day = ", ".join(f"{d}: +{fmt_ex(v['profit'])} Ex" for d, v in recent if v["profit"])
        self.profit_by_day.setText(f"Recent days (profit, known-cost only): {by_day}" if by_day else
                                   "Recent days: no known-cost profit yet.")
        top = profit_per_item(sales)[:5]
        per_item = ", ".join(f"{n}: +{fmt_ex(p)} Ex" if p is not None else f"{n}: profit unknown"
                             for n, _r, p, _c in top)
        self.profit_per_item.setText(f"Best items: {per_item}" if per_item else "")

    def _export_ledger(self) -> None:
        rows, fields = ledger_rows(self.db.get_sales(self.league))
        self._export_file("Export profit ledger", "profit-ledger.csv", rows, fields)

    def _log_sale_from_plan(self, step=None) -> None:
        """Open the Profit tab with the sell-plan step pre-filled (one click).

        Called from the Sell plan card; step defaults to the first plan step.
        The user still confirms the price/qty — nothing is logged silently.
        """
        if not self.market:
            return
        plan = plan_sales(self.db.get_stash(self.league), self.by_id, self.forecaster, self._goal_ex())
        if not plan.steps:
            self.statusBar().showMessage("No sell plan steps to log yet")
            return
        s = step or plan.steps[0]
        self.tabs.setCurrentIndex(6)
        self.sale_item.setEditText(s.item.name)
        self.sale_qty.setValue(s.qty)
        self.sale_price.setValue(round(s.item.exalt_value, 2))
        self.sale_cost_unknown.setChecked(True)
        self.sale_when.setDateTime(datetime.datetime.now())
        self.statusBar().showMessage(f"Sale pre-filled from plan: {s.qty}× {s.item.name} — check the price, then Log sale")

    # ------------------------------------------------- one-click Sold (0.5.0)
    def _selected_plan_step(self) -> SellStep | None:
        """The plan step on the selected row, or None. The view wraps the
        model in a SortProxy, so the payload comes from OBJ_ROLE."""
        if not hasattr(self, "plan_view"):
            return None
        idx = self.plan_view.selectionModel().selectedRows()
        if not idx:
            return None
        step = self.plan_view.model().data(idx[0], OBJ_ROLE)
        return step if isinstance(step, SellStep) else None

    def _sold_clicked(self, step: SellStep | None = None) -> None:
        """Log the selected (or first) sell-plan step as sold, after one
        confirmation. The sale goes to the ledger, the units leave the
        stash, and the plan refresh drops or shrinks the step."""
        if not self.market:
            self.statusBar().showMessage("Load prices first, then mark a step sold.")
            return
        plan = plan_sales(self.db.get_stash(self.league), self.by_id, self.forecaster, self._goal_ex())
        if not plan.steps:
            self.statusBar().showMessage("No sell plan steps to mark sold yet")
            return
        step = step or self._selected_plan_step() or plan.steps[0]
        dlg = SoldDialog(self, step)
        if dlg.exec() != QDialog.Accepted:
            return
        qty, price, notes = dlg.values()
        try:
            sale = log_plan_sale(self.db, self.league, step, qty, price, None, notes)
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot log sale", str(exc))
            return
        self._last_sale = sale
        self.refresh_stash()
        self.refresh_plan()
        self.refresh_ledger()
        self.statusBar().showMessage(
            f"Sold {sale.qty}× {sale.name} for {fmt_ex(sale.revenue_ex)} Ex — Undo last sale to reverse it")

    def _undo_last_sale(self) -> None:
        """Reverse the last sale logged from the plan: delete it from the
        ledger and put its units back in the stash."""
        if self._last_sale is None:
            self.statusBar().showMessage("Nothing to undo — no sale logged from the plan yet")
            return
        sale = undo_sale(self.db, self.league, self._last_sale.sale_id)
        if sale is None:
            self._last_sale = None
            self.statusBar().showMessage("That sale is already gone from the ledger")
            return
        self._last_sale = None
        self.refresh_stash()
        self.refresh_plan()
        self.refresh_ledger()
        self.statusBar().showMessage(f"Undid sale: {sale.qty}× {sale.name} back in the stash")

    # ------------------------------------------------------------ market map
    def _build_marketmap_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        bar = QHBoxLayout()
        bar.addWidget(subtle("Category", wrap=False))
        self.mm_cat = QComboBox()
        self.mm_cat.addItems(EXCHANGE_CATEGORIES)
        self.mm_cat.setCurrentText("Currency")
        self.mm_cat.currentTextChanged.connect(self.refresh_marketmap)
        bar.addWidget(self.mm_cat)
        bar.addWidget(subtle("Click a tile to open the item in the Advisor."), stretch=1)
        lay.addLayout(bar)
        self.mm_header = section("")
        lay.addWidget(self.mm_header)
        self.mm_view = TreemapView()
        lay.addWidget(self.mm_view, stretch=1)
        # Legend: colour scale capped at +/-15%, dark grey for items
        # with no change data, hatched for the grouped smaller items.
        legend = QHBoxLayout()
        legend.setSpacing(6)
        legend.addWidget(subtle("-15%", wrap=False))
        scale = QLabel()
        scale.setFixedSize(180, 10)
        scale.setStyleSheet(
            "background: qlineargradient(x1:0, y1:0, x2:1, y2:0, "
            "stop:0 #8f2d2d, stop:0.5 #6f665b, stop:1 #1f9d55); border-radius: 2px;")
        legend.addWidget(scale)
        legend.addWidget(subtle("+15%", wrap=False))
        no_data = QLabel("■")
        no_data.setStyleSheet("color: #3a3835;")
        legend.addWidget(no_data)
        legend.addWidget(subtle("no change data", wrap=False))
        legend.addWidget(subtle("▨", wrap=False))
        legend.addWidget(subtle("smaller items", wrap=False))
        legend.addStretch()
        lay.addLayout(legend)
        lay.addWidget(subtle(
            "Tile size: log-scaled 24h volume from poe.ninja; colour: "
            "7d change capped at ±15%. Top 24 by volume; the rest are grouped."))
        return w

    def refresh_marketmap(self, *_):
        if not self.market or not hasattr(self, "mm_view"):
            return
        category = self.mm_cat.currentText()
        tiles = treemap_tiles(self.market.items, category)
        self.mm_view.set_tiles(tiles, self._open_marketmap_item, self.icons.get)
        # Group header: the selected category's share of all traded
        # volume. The map itself stays single-category — the app's
        # categories have no sub-groups to draw headers for.
        total_vol = sum(it.volume_divine for it in self.market.items)
        cat_vol = sum(it.volume_divine for it in self.market.items
                      if it.category == category)
        share = (100.0 * cat_vol / total_vol) if total_vol > 0 else 0.0
        self.mm_header.setText(f"{category.upper()}  {share:.1f}% of traded volume")

    def _on_icon_ready(self, _url: str) -> None:
        """An orb icon finished downloading: fill it into the Movers
        cells and the Market Map tiles. Cheap — only existing widgets
        get their pixmap/icon set, nothing is rebuilt."""
        if hasattr(self, "movers_rising"):
            self._refresh_mover_icons()
        if hasattr(self, "mm_view"):
            self.mm_view.refresh_icons()

    def _set_icon_label(self, label: QLabel, item, size: int = 24) -> None:
        icon = self.icons.get(item.image_url) if item is not None and item.image_url else None
        if icon is not None and not icon.isNull():
            label.setPixmap(icon.pixmap(size, size))
        else:
            label.clear()

    def _refresh_mover_icons(self) -> None:
        rising, falling = getattr(self, "_movers_items", ([], []))
        for cells, items in ((self.movers_rising, rising),
                             (self.movers_falling, falling)):
            for i, (icon_label, _text) in enumerate(cells):
                self._set_icon_label(icon_label, items[i] if i < len(items) else None)
        if hasattr(self, "movers_trend_icon"):
            self._set_icon_label(self.movers_trend_icon,
                                 rising[0] if rising else None, size=20)

    def _select_advisor_item(self, item_id: str) -> bool:
        """Select an item's row in the Advisor table, scroll it into
        view and fill the detail panel. Returns False when the item is
        not in the current (filtered, capped) recommendation list.

        The view sits behind a sort proxy, so the source row must be
        mapped through the proxy — selectRow(source_row) selected the
        wrong row whenever the user had sorted by another column, and
        nothing scrolled the row into view."""
        for r, rec in enumerate(self.recs):
            if rec.item.item_id != item_id:
                continue
            proxy_index = self.adv_proxy.mapFromSource(self.adv_model.index(r, 0))
            if not proxy_index.isValid():
                return False
            if not self.adv_details.isChecked():
                self.adv_details.setChecked(True)
            self.adv_view.setCurrentIndex(proxy_index)
            self.adv_view.selectRow(proxy_index.row())
            self.adv_view.scrollTo(proxy_index, QAbstractItemView.PositionAtCenter)
            self._ensure_advisor_row_visible(proxy_index)
            # Again once layout settles after the tab switch.
            QTimer.singleShot(0, lambda idx=proxy_index: self._ensure_advisor_row_visible(idx))
            # Explicit: if the row was already selected, selectionChanged
            # does not fire again and the detail panel would stay stale.
            self._show_detail(rec)
            return True
        return False

    def _ensure_advisor_row_visible(self, proxy_index) -> None:
        """Scroll the Advisor tab itself so the selected row is inside
        the window. The table sits in a scroll area and its last rows
        can be below the fold even after the table scrolls to them."""
        if not hasattr(self, "adv_scroll") or not proxy_index.isValid():
            return
        rect = self.adv_view.visualRect(proxy_index)
        if rect.isEmpty():
            return
        viewport = self.adv_scroll.viewport()
        bottom = self.adv_view.viewport().mapTo(viewport, rect.bottomLeft()).y()
        top = self.adv_view.viewport().mapTo(viewport, rect.topLeft()).y()
        bar = self.adv_scroll.verticalScrollBar()
        if bottom > viewport.height():
            bar.setValue(bar.value() + bottom - viewport.height() + 8)
        elif top < 0:
            bar.setValue(bar.value() + top - 8)

    def _open_marketmap_item(self, item_id: str) -> None:
        """Market Map tile click: open the item in the Advisor.

        0.7.1 only switched tabs and tried selectRow on the filtered
        list, so an item hidden by the category/search/illiquid/
        keep-worthy filters (or past the 200-row cap) never got
        selected — the click appeared to do nothing but change tab.
        Now the filters that hide the item are cleared in stages,
        least intrusive first, until the row exists."""
        it = self.by_id.get(item_id)
        if not it:
            return
        self.tabs.setCurrentIndex(0)
        self._adv_include_item_id = item_id
        # Stage 1: clear the search, show the item's own category.
        # Filter widgets are signal-blocked while adjusted so each
        # stage refreshes the table once, not once per widget.
        for w in (self.adv_search, self.adv_cat, self.adv_liquid, self.adv_keep_only):
            w.blockSignals(True)
        try:
            self.adv_search.clear()
            self.adv_cat.setCurrentText(it.category)
        finally:
            for w in (self.adv_search, self.adv_cat, self.adv_liquid, self.adv_keep_only):
                w.blockSignals(False)
        self.refresh_advisor()
        if self._select_advisor_item(item_id):
            return
        # Stage 2: the hide-illiquid / keep-worthy filters hid it.
        for w in (self.adv_liquid, self.adv_keep_only):
            w.blockSignals(True)
            w.setChecked(False)
            w.blockSignals(False)
        self.refresh_advisor()
        if self._select_advisor_item(item_id):
            return
        # Stage 3: past the 200-row cap — searching the exact name
        # narrows the ranking to (almost) just this item.
        self.adv_search.blockSignals(True)
        self.adv_search.setText(it.name)
        self.adv_search.blockSignals(False)
        self.refresh_advisor()
        if self._select_advisor_item(item_id):
            return
        self.statusBar().showMessage(f"{it.name} has no Advisor row at your current stage")

    # -------------------------------------------------------------- portfolio
    def _build_portfolio_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        sums = QHBoxLayout()
        self.k_pf_total = KpiCard("Portfolio value")
        self.k_pf_div = KpiCard("In Divines")
        self.k_pf_items = KpiCard("Priced items")
        for k in (self.k_pf_total, self.k_pf_div, self.k_pf_items):
            sums.addWidget(k)
        lay.addLayout(sums)
        lay.addWidget(subtle("Your My Stash, valued at live prices. Read-only — nothing here "
                             "changes your stash. One total is recorded per day and charted below."))
        self.pf_model = RowModel([
            Col("name", "Item", "name"),
            Col("qty", "Qty", "num"),
            Col("each", "Each (Ex)", "num", fmt_ex),
            Col("total", "Total (Ex)", "num", fmt_ex),
            Col("share", "Share", "num", lambda v: f"{v:.1f}%"),
        ], self.icons)
        self.pf_view, _ = make_view(self.pf_model, stretch_col=0, sortable=False,
                                 settings=self.settings, widths_key="portfolio")
        set_empty_hint(self.pf_view, "Your stash is empty.\nAdd items in My Stash to see their value here.")
        lay.addWidget(self.pf_view, stretch=1)
        self.pf_unpriced = subtle("")
        lay.addWidget(self.pf_unpriced)
        lay.addWidget(subtle("Portfolio value over time"))
        self.pf_chart = PriceChart()
        self.pf_chart.setMaximumHeight(220)
        lay.addWidget(self.pf_chart)
        return w

    def refresh_portfolio(self, *_):
        if not self.market or not hasattr(self, "pf_model"):
            return
        rates = self.market.rates
        pf = value_portfolio(self.db.get_stash(self.league), self.by_id,
                             rates.get("exalts_per_divine", 0.0))
        self.k_pf_total.set(f"{fmt_ex(pf.total_ex)} Ex")
        self.k_pf_div.set(f"{fmt_ex(pf.total_divine)} Div")
        priced = sum(1 for r in pf.rows if r.item is not None)
        self.k_pf_items.set(f"{priced} / {len(pf.rows)}")
        self.pf_model.set_rows([
            {"name": r.entry.name, "qty": r.entry.qty,
             "each": r.item.exalt_value if r.item else 0.0,
             "total": r.value_ex, "share": r.share_pct,
             "_icon": r.item.image_url if r.item else ""}
            for r in pf.rows
        ])
        self.pf_unpriced.setText(
            ("No live price for: " + ", ".join(pf.unpriced) + " — counted as 0, never guessed.")
            if pf.unpriced else "")
        hist = self.db.get_portfolio_history(self.league)
        if len(hist) >= 2:
            self.pf_chart.show_item("Portfolio", pf.total_ex, [],
                                    [(ts, v) for ts, v, _ in hist])
        elif len(hist) == 1:
            self.pf_chart.show_empty("Portfolio — one point recorded, the chart needs two days")
        else:
            self.pf_chart.show_empty("Portfolio — no history yet, one point is recorded per day")

    # --------------------------------------------------------------- settings
    def _build_settings_tab(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

        left, l = card(margins=(18, 16, 18, 16))
        l.addWidget(section("General"))
        form = QFormLayout()
        form.setVerticalSpacing(10)
        lrow = QHBoxLayout()
        self.league_edit = QComboBox()
        self.league_edit.setEditable(True)
        self.league_edit.addItems(KNOWN_LEAGUES)
        self.league_edit.setCurrentText(DEFAULT_LEAGUE)
        self.league_edit.setToolTip("Pick a league poe.ninja knows, or type a new one exactly as poe.ninja spells it.")
        apply_btn = ghost("Apply")
        apply_btn.clicked.connect(self._apply_league)
        lrow.addWidget(self.league_edit, stretch=1)
        lrow.addWidget(apply_btn)
        form.addRow("League", lrow)
        self.league_note = subtle("League names change each season — update this when a new league starts.")
        form.addRow("", self.league_note)
        self.refresh_min = QSpinBox()
        self.refresh_min.setRange(0, 240)
        self.refresh_min.setSuffix(" min")
        self.refresh_min.setSpecialValueText("Off")
        self.refresh_min.setToolTip("Minimum 20 min - poe.ninja asks tools not to hammer their API")
        self.refresh_min.valueChanged.connect(self._apply_refresh_interval)
        form.addRow("Auto-refresh", self.refresh_min)
        self.tray_close = QCheckBox("Keep running in the system tray when closed")
        form.addRow("", self.tray_close)
        self.notif_on = QCheckBox("Desktop notifications (alerts && price checks)")
        form.addRow("", self.notif_on)
        # 0.7.5: app updates. The check runs once a day at most and
        # never installs anything on its own — Update is always a click.
        self.update_check_cb = QCheckBox("Check for new versions")
        self.update_check_cb.setToolTip("Check GitHub releases once a day; a newer version shows a banner with an Update button")
        self.update_check_cb.toggled.connect(
            lambda checked: self.settings.setValue("update_check_on", checked))
        form.addRow("App updates", self.update_check_cb)
        upd_row = QHBoxLayout()
        self.update_now_btn = QPushButton("Check for updates now")
        self.update_now_btn.clicked.connect(self._check_updates_now)
        upd_row.addWidget(self.update_now_btn)
        self.update_status = subtle("")
        upd_row.addWidget(self.update_status, stretch=1)
        upd_row.addStretch()
        form.addRow("", upd_row)
        l.addLayout(form)

        l.addSpacing(10)
        l.addWidget(section("Flip Finder thresholds"))
        l.addWidget(subtle("A flip is only shown if it clears all of these — profit, spread, "
                           "liquidity, and daily volume. Thin or stale flips are hidden, not shown as bargains."))
        flip_form = QFormLayout()
        flip_form.setVerticalSpacing(10)
        self.flip_min_profit_s = QDoubleSpinBox()
        self.flip_min_profit_s.setRange(0, 1000)
        self.flip_min_profit_s.setSuffix(" Ex")
        self.flip_min_profit_s.valueChanged.connect(self._save_flip_settings)
        self.flip_min_roi_s = QDoubleSpinBox()
        self.flip_min_roi_s.setRange(0, 500)
        self.flip_min_roi_s.setSuffix(" %")
        self.flip_min_roi_s.valueChanged.connect(self._save_flip_settings)
        self.flip_min_liq_s = QSpinBox()
        self.flip_min_liq_s.setRange(0, 100)
        self.flip_min_liq_s.valueChanged.connect(self._save_flip_settings)
        self.flip_min_vol_s = QDoubleSpinBox()
        self.flip_min_vol_s.setRange(0, 100000)
        self.flip_min_vol_s.setSuffix(" Divine/day")
        self.flip_min_vol_s.valueChanged.connect(self._save_flip_settings)
        flip_form.addRow("Min profit", self.flip_min_profit_s)
        flip_form.addRow("Min spread (ROI)", self.flip_min_roi_s)
        flip_form.addRow("Min liquidity", self.flip_min_liq_s)
        flip_form.addRow("Min daily volume", self.flip_min_vol_s)
        l.addLayout(flip_form)
        l.addSpacing(10)
        l.addWidget(section("Background collector"))
        if sys.platform == "win32":
            l.addWidget(subtle("The hourly collector is a systemd timer, which is Linux-only. "
                               "On Windows, the hourly GitHub Actions collector covers this instead — "
                               "its snapshots are merged by Snapshot sync below."))
        else:
            l.addWidget(subtle("A systemd user timer saves a price snapshot every hour, even when the app is closed. "
                               "More history = a better ML model and real charts. It also fires your watchlist alerts."))
        self.col_status = subtle("")
        l.addWidget(self.col_status)
        crow = QHBoxLayout()
        b_inst = QPushButton("Install hourly collector")
        b_inst.clicked.connect(self._install_collector)
        b_rm = QPushButton("Remove")
        b_rm.setObjectName("Danger")
        b_rm.clicked.connect(self._remove_collector)
        crow.addWidget(b_inst)
        crow.addWidget(b_rm)
        crow.addStretch()
        l.addLayout(crow)
        l.addSpacing(10)
        l.addWidget(section("History backfill"))
        l.addWidget(subtle("Fetch daily prices back to league launch for the top 50 items by volume, "
                           "from poe.ninja's details endpoint. Each item is checked against the 7-day "
                           "sparkline before it is stored; items that fail are skipped. Runs once, "
                           "in the background — it does not run on load."))
        self.backfill_status = subtle("")
        l.addWidget(self.backfill_status)
        brow = QHBoxLayout()
        self.backfill_btn = QPushButton("Backfill history from league launch")
        self.backfill_btn.setToolTip("Top 50 items by volume, one request every 0.4s, about a minute")
        self.backfill_btn.clicked.connect(self._start_backfill)
        brow.addWidget(self.backfill_btn)
        brow.addStretch()
        l.addLayout(brow)
        l.addSpacing(10)
        l.addWidget(section("Snapshot sync"))
        l.addWidget(subtle("The hourly GitHub Actions collector saves snapshots to the "
                           "data/snapshots branch. The app merges those rows into your "
                           "local database at startup, at most once a day — snapshots and "
                           "backfill rows only, never your stash, sales ledger, watchlist "
                           "or settings. A merge never replaces your database file."))
        self.sync_status = subtle("")
        l.addWidget(self.sync_status)
        srow = QHBoxLayout()
        self.sync_btn = QPushButton("Sync snapshots now")
        self.sync_btn.setToolTip("Fetch the snapshots branch and merge its price history")
        self.sync_btn.clicked.connect(self._start_snapshot_sync)
        srow.addWidget(self.sync_btn)
        srow.addStretch()
        l.addLayout(srow)
        l.addSpacing(10)
        l.addWidget(section("Desktop integration"))
        drow = QHBoxLayout()
        self.menu_btn = ghost("Add to application menu")
        self.menu_btn.clicked.connect(self._install_menu)
        self.autostart_cb = QCheckBox("Launch at login (starts hidden in the tray)")
        self.autostart_cb.setChecked(desktop_integration.autostart_enabled())
        self.autostart_cb.toggled.connect(desktop_integration.set_autostart)
        drow.addWidget(self.menu_btn)
        drow.addWidget(self.autostart_cb)
        drow.addStretch()
        l.addLayout(drow)
        if not desktop_integration.is_supported():
            # .desktop menu/autostart entries are Linux-only; the buttons
            # would write files Windows never reads, so disable them
            # instead of pretending they worked.
            self.menu_btn.setEnabled(False)
            self.autostart_cb.setEnabled(False)
            l.addWidget(subtle(desktop_integration.WINDOWS_NOTE))
        l.addSpacing(10)
        l.addWidget(section("Keyboard shortcuts"))
        l.addWidget(subtle("F5 or Ctrl+R — refresh prices · Ctrl+F — search items · "
                           "Ctrl+1 to Ctrl+9, Ctrl+0 — switch tabs · Ctrl+E — export stash · Ctrl+Q — quit"))
        l.addSpacing(10)
        l.addWidget(section("Diagnostics"))
        diag_row = QHBoxLayout()
        b_diag = ghost("Copy diagnostics")
        b_diag.setToolTip("Copies app version, league, last sync and recent log lines to the clipboard")
        b_diag.clicked.connect(self._copy_diagnostics)
        diag_row.addWidget(b_diag)
        diag_row.addStretch()
        l.addLayout(diag_row)
        l.addSpacing(10)
        l.addWidget(subtle(f"Data folder: {DATA_DIR}"))
        l.addStretch()
        lay.addWidget(left, stretch=1)

        right, r = card(margins=(18, 16, 18, 16))
        r.addWidget(section("ML model diagnostics"))
        self.diag = QLabel("")
        self.diag.setWordWrap(True)
        self.diag.setTextFormat(Qt.RichText)
        self.diag.setAlignment(Qt.AlignTop)
        r.addWidget(self.diag, stretch=1)
        lay.addWidget(right, stretch=1)
        # 0.3.3: this tab's content is ~780px tall and, like the detail
        # panel, has no table to absorb a short window — on a 768px screen
        # Diagnostics / the data-folder line sat below the fold with no
        # scroll. Wrap the whole tab so it scrolls vertically.
        scroll = QScrollArea()
        scroll.setWidget(w)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        return scroll

    # ------------------------------------------------------------------- tray
    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip("PoE 2 Market & Farm Advisor")
        menu = QMenu()
        a_show = QAction("Show", self)
        a_show.triggered.connect(self._show_window)
        a_ref = QAction("Refresh prices", self)
        a_ref.triggered.connect(lambda: self.load_market(force=True))
        a_quit = QAction("Quit", self)
        a_quit.triggered.connect(self._quit)
        for a in (a_show, a_ref, a_quit):
            menu.addAction(a)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: reason == QSystemTrayIcon.Trigger and self._show_window())
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def _show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _quit(self) -> None:
        self._really_quit = True
        self.close()

    def notify(self, title: str, msg: str) -> None:
        if not self.notif_on.isChecked():
            return
        if self.tray.isVisible() and QSystemTrayIcon.supportsMessages():
            self.tray.showMessage(title, msg, app_icon(), 6000)
        else:
            notify_send(title, msg)

    # --------------------------------------------------------------- settings
    def _load_settings(self) -> None:
        s = self.settings
        self.league_edit.setCurrentText(s.value("league", DEFAULT_LEAGUE))
        # Saved "act" is the full stage name; the combo shows the short
        # name, so match on item data, not on the displayed text.
        idx = self.act_combo.findData(s.value("act", "Act 4 (Lv 46–54)"))
        if idx >= 0:
            self.act_combo.setCurrentIndex(idx)
        self.level_spin.setValue(int(s.value("level", 53)))
        self.goal_spin.setValue(float(s.value("goal", 50)))
        self.goal_curr.setCurrentText(s.value("goal_curr", "Exalted Orb"))
        self.adv_cat.setCurrentText(s.value("category", "All"))
        self.refresh_min.setValue(int(s.value("refresh_min", 30)))
        self.tray_close.setChecked(s.value("tray_close", True, type=bool))
        self.notif_on.setChecked(s.value("notif_on", True, type=bool))
        if hasattr(self, "update_check_cb"):
            self.update_check_cb.setChecked(s.value("update_check_on", True, type=bool))
            self._refresh_update_status()
        geo = s.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
            # 0.3.3: a geometry saved on a bigger monitor — or from the old
            # 1380x860 default — must not reopen taller/wider than this
            # screen, or the bottom is cut off again on a laptop.
            self._clamp_to_screen()
        if hasattr(self, "adv_details"):
            self.adv_details.setChecked(s.value("show_details", True, type=bool))
        self._stash_sort_col = max(0, min(5, int(s.value("stash_sort_col", 0))))
        self._stash_sort_order = (Qt.DescendingOrder if int(s.value("stash_sort_desc", 0))
                                  else Qt.AscendingOrder)
        if hasattr(self, "adv_split"):
            state = s.value("adv_split_state")
            if state is not None:
                self.adv_split.restoreState(state)
        self.col_status.setText("Status: " + collector.status())
        self._refresh_sync_status()
        if hasattr(self, "flip_min_profit_s"):
            # Block signals while loading: otherwise setValue fires
            # _save_flip_settings, which would write the spinboxes' initial
            # 0 values into QSettings and refresh flips before any market
            # is loaded (that is how stale 0 thresholds got persisted).
            for spin in (self.flip_min_profit_s, self.flip_min_roi_s,
                         self.flip_min_liq_s, self.flip_min_vol_s):
                spin.blockSignals(True)
            self.flip_min_profit_s.setValue(float(s.value("flip_min_profit", FLIP_MIN_PROFIT_EX)))
            self.flip_min_roi_s.setValue(float(s.value("flip_min_roi", FLIP_MIN_ROI_PCT)))
            self.flip_min_liq_s.setValue(int(s.value("flip_min_liq", FLIP_MIN_LIQUIDITY)))
            self.flip_min_vol_s.setValue(float(s.value("flip_min_vol", FLIP_MIN_VOLUME_DIVINE)))
            for spin in (self.flip_min_profit_s, self.flip_min_roi_s,
                         self.flip_min_liq_s, self.flip_min_vol_s):
                spin.blockSignals(False)

    def _save_settings(self) -> None:
        s = self.settings
        s.setValue("league", self.league)
        s.setValue("act", self._stage())
        s.setValue("level", self.level_spin.value())
        s.setValue("goal", self.goal_spin.value())
        s.setValue("goal_curr", self.goal_curr.currentText())
        s.setValue("category", self.adv_cat.currentText())
        s.setValue("refresh_min", self.refresh_min.value())
        s.setValue("tray_close", self.tray_close.isChecked())
        s.setValue("notif_on", self.notif_on.isChecked())
        if hasattr(self, "update_check_cb"):
            s.setValue("update_check_on", self.update_check_cb.isChecked())
        s.setValue("clipboard_on", self.pc_toggle.isChecked())
        s.setValue("geometry", self.saveGeometry())
        if hasattr(self, "adv_details"):
            s.setValue("show_details", self.adv_details.isChecked())
        s.setValue("stash_sort_col", self._stash_sort_col)
        s.setValue("stash_sort_desc", 1 if self._stash_sort_order == Qt.DescendingOrder else 0)
        if hasattr(self, "adv_split"):
            s.setValue("adv_split_state", self.adv_split.saveState())

    def _clamp_to_screen(self) -> None:
        """Shrink/move the window into the primary screen's available area.

        Called after restoring a saved geometry: without it a window saved
        on a larger display reopens overflowing a smaller one, with the
        status bar and lower content unreachable.
        """
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        w = min(max(self.width(), self.minimumWidth()), avail.width())
        h = min(max(self.height(), self.minimumHeight()), avail.height())
        if (w, h) != (self.width(), self.height()):
            self.resize(w, h)
        x = max(avail.left(), min(self.x(), avail.right() - 100))
        y = max(avail.top(), min(self.y(), avail.bottom() - 100))
        if (x, y) != (self.x(), self.y()):
            self.move(x, y)

    def _apply_refresh_interval(self) -> None:
        if not hasattr(self, "refresh_timer"):
            return
        m = self.refresh_min.value()
        if m == 0:
            self.refresh_timer.stop()
        else:
            self.refresh_timer.start(max(20, m) * 60_000)

    def _stop_workers(self, timeout_ms: int = 30_000) -> bool:
        """Wait for every background QThread to finish; True when none runs.

        Qt aborts the process if a QThread object is destroyed while its
        thread is still running ("QThread: Destroyed while thread '' is
        still running", exit 134). That killed CI run 50565731324 on
        Python 3.11: the tests close the window with win.close(), which
        only *posts* a close event, and the window — with its still-running
        DataWorker/MLWorker — is garbage-collected before the event is
        delivered, so closeEvent's waits never run. Every worker here is
        bounded (fetcher timeouts, bounded ML training, finite backfill /
        sync), so a generous wait ends; the return value tells the caller
        whether it is safe to destroy the window yet. It also sets
        _shutting_down first: a worker's done signal is queued, so it can
        be delivered after this returns — without the flag, _on_loaded
        would start a fresh MLWorker on a window about to be destroyed.
        """
        self._shutting_down = True
        workers = [w for w in (self.worker, self._ml_worker,
                               self._backfill_worker, self._sync_worker,
                               self._scout_worker, self._update_check_worker,
                               self._update_download_worker)
                   if w is not None]
        stopped = True
        for worker in workers:
            if worker.isRunning():
                worker.wait(timeout_ms)
                stopped = stopped and not worker.isRunning()
        return stopped

    def _retry_close(self) -> None:
        """Close again once deferred workers have finished (see closeEvent)."""
        self._close_pending = False
        self.close()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._save_settings()
        if not self._really_quit and self.tray_close.isChecked() and self.tray.isVisible():
            self.hide()
            event.ignore()
            if not self.settings.value("tray_hint_shown", False, type=bool):
                self.notify("Still running", "PoE 2 Market Advisor keeps running in the tray. Right-click the icon to quit.")
                self.settings.setValue("tray_hint_shown", True)
            return
        if not self._stop_workers():
            # A worker is still running after the waits: destroying the
            # window now would abort the process (see _stop_workers).
            # Hide, and close again once every worker has finished.
            self.hide()
            event.ignore()
            if not getattr(self, "_close_pending", False):
                self._close_pending = True
                for worker in (self.worker, self._ml_worker,
                               self._backfill_worker, self._sync_worker,
                               self._scout_worker):
                    if worker is not None and worker.isRunning():
                        worker.finished.connect(self._retry_close)
            return
        self.tray.hide()
        event.accept()
        QApplication.quit()

    def _copy_diagnostics(self) -> None:
        from poe2_market_ml.config import APP_VERSION, LOG_FILE_NAME
        from poe2_market_ml.data.storage import LOG_DIR

        lines = [
            f"poe2-market-ml {APP_VERSION}",
            f"League: {self.league}",
            f"Items loaded: {len(self.market.items) if self.market else 0}",
            f"Rates live: {self.market.rates_live if self.market else '—'}",
            f"Errors: {self.market.errors if self.market else '—'}",
        ]
        log_path = LOG_DIR / LOG_FILE_NAME
        if log_path.exists():
            try:
                tail = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-20:]
                lines += ["", "Recent log:"] + tail
            except OSError:
                pass
        QGuiApplication.clipboard().setText("\n".join(lines))
        self.statusBar().showMessage("Diagnostics copied to clipboard")

    # ------------------------------------------------------------ data loading
    def load_market(self, force: bool, cache_only: bool = False) -> None:
        if getattr(self, "_shutting_down", False):
            return  # teardown started: start no new worker (see _stop_workers)
        if self.worker and self.worker.isRunning():
            if not self._load_timed_out:
                # Was a silent no-op: F5 / Retry while a load was running
                # looked broken with no feedback at all.
                self.statusBar().showMessage("Still loading — please wait for the current load to finish.")
                return
            # The watchdog already fired: the previous load is stuck. Give it
            # a brief chance to finish, then start a fresh load — but never
            # run two workers at once.
            log.warning("load #%d: previous worker timed out, waiting briefly before retry", self._load_seq)
            self.worker.wait(2000)
            if self.worker.isRunning():
                self._show_banner("The previous load is still running — please wait a little longer, "
                                  "or restart the app if it stays stuck.")
                self.statusBar().showMessage("Previous load still running — Retry did not start a second load.")
                return
            log.info("load #%d: timed-out worker finished during the retry wait", self._load_seq)
        # Forced refreshes are throttled: poe.ninja's cache is 20 minutes,
        # so hammering Refresh only burns their rate limit (REVIEW M5).
        if force and not cache_only:
            now = time.time()
            if now - self._last_forced_refresh < MIN_FORCED_REFRESH_INTERVAL_SECONDS:
                self.statusBar().showMessage("Prices were just refreshed — showing the latest data instead.")
                return
            self._last_forced_refresh = now
        try:
            league = validate_league(self.league)
        except ValueError as exc:
            self._show_banner(f"League name problem: {exc} Fix it in Settings, then retry.")
            self.statusBar().showMessage(str(exc))
            return
        self._load_seq += 1
        self._load_started_at = time.monotonic()
        self._load_timed_out = False
        self.refresh_btn.setEnabled(False)
        self.refresh_btn.setText("Loading…")
        self.statusBar().showMessage("Loading cached prices…" if cache_only else
                                     "Fetching poe.ninja exchange data…")
        log.info("load #%d started: league=%r force=%s cache_only=%s",
                 self._load_seq, league, force, cache_only)
        self.worker = DataWorker(league, force, cache_only, seq=self._load_seq)
        self.worker.done.connect(self._on_loaded)
        self.worker.failed.connect(self._on_failed)
        try:
            self.worker.start()
        except Exception:
            log.exception("load #%d: failed to start worker", self._load_seq)
            self._load_watchdog.stop()
            self.refresh_btn.setEnabled(True)
            self.refresh_btn.setText("Refresh")
            self._show_banner("Could not start the price load — try Refresh. Details are in the log.")
            return
        self._load_watchdog.start(WORKER_TIMEOUT_SECONDS * 1000)

    def _on_load_timeout(self) -> None:
        """Watchdog: the worker has not reported back in 60s.

        Surface it and re-enable Refresh. Do NOT kill the thread (unsafe);
        a late done/failed from it is ignored as stale (see _on_loaded /
        _on_failed sender checks), and Retry only starts a fresh load once
        the old worker is confirmed finished (see load_market).
        """
        if not self.worker or not self.worker.isRunning():
            return  # finished just as the timer fired — nothing to do
        elapsed = time.monotonic() - self._load_started_at
        log.warning("load #%d timed out after %.0fs with no result — worker may be stuck "
                    "(fetch / SQLite lock); model training runs separately now and cannot "
                    "block a load. Check the last 'worker #' lines in ~/.cache/poe2-market-ml/logs/poe2-market-ml.log",
                    self._load_seq, elapsed)
        self._load_timed_out = True
        self.refresh_btn.setEnabled(True)
        self.refresh_btn.setText("Refresh")
        self._show_banner(f"Still loading after {WORKER_TIMEOUT_SECONDS}s — the price load seems stuck. "
                          "Try Refresh; if it stays stuck, restart the app and paste the last "
                          "'worker #' lines from ~/.cache/poe2-market-ml/logs/poe2-market-ml.log.")
        self.statusBar().showMessage(f"Load timed out after {WORKER_TIMEOUT_SECONDS}s — try Refresh.")

    def _show_banner(self, text: str, show_retry: bool = True) -> None:
        self.banner.setText(text)
        self.banner.show()
        self.banner_retry.setVisible(show_retry)

    def _hide_banner(self) -> None:
        self.banner.hide()
        self.banner_retry.hide()

    # ------------------------------------------------------------ app updates
    def _check_for_updates(self, manual: bool = False) -> None:
        """Start a release check unless it is switched off, already
        running, or (for automatic checks) done within the last day."""
        if getattr(self, "_shutting_down", False) or self._update_installing:
            return
        if not manual and not self.settings.value("update_check_on", True, type=bool):
            return
        if self._update_check_worker is not None and self._update_check_worker.isRunning():
            return
        if not manual:
            last = int(self.settings.value("update_last_check", 0) or 0)
            if last and time.time() - last < 24 * 3600:
                return
        self.settings.setValue("update_last_check", int(time.time()))
        self._update_check_seq += 1
        worker = UpdateCheckWorker(APP_VERSION, seq=self._update_check_seq)
        self._update_check_worker = worker
        worker.done.connect(self._on_update_checked)
        worker.failed.connect(self._on_update_check_failed)
        worker.start()

    def _check_updates_now(self) -> None:
        """Settings button: check right away, even if switched off."""
        if hasattr(self, "update_status"):
            self.update_status.setText("Checking…")
        self._check_for_updates(manual=True)

    def _refresh_update_status(self) -> None:
        """Settings line: current version and last check time."""
        if not hasattr(self, "update_status"):
            return
        last = int(self.settings.value("update_last_check", 0) or 0)
        when = (datetime.datetime.fromtimestamp(last).strftime("%d %b %H:%M")
                if last else "never")
        self.update_status.setText(f"Version {APP_VERSION} · last check {when}")

    def _on_update_checked(self, release) -> None:
        self._refresh_update_status()
        if release is None:
            if hasattr(self, "update_status"):
                self.update_status.setText(f"Version {APP_VERSION} · up to date")
            return
        if str(self.settings.value("update_dismissed_version", "")) == release.tag:
            return  # dismissed this version; check again only when a newer one appears
        self._update_release = release
        packaged, _d, _e = install_info()
        notes = f" — {release.short_notes}" if release.short_notes else ""
        self.update_label.setText(f"Version {release.version} is out{notes}")
        if packaged:
            self.update_btn.setText("Update")
            self.update_btn.setToolTip("Download and install the new version, then restart on it")
        else:
            # Dev install: there is no packaged folder to swap, so the
            # button opens the release page instead of pretending to update.
            self.update_btn.setText("View release")
            self.update_btn.setToolTip("You are running from source — download the new release from GitHub")
        self.update_btn.setEnabled(True)
        self.update_dismiss.show()
        self.update_progress.hide()
        self.update_banner.show()
        log.info("update available: %s (current %s)", release.tag, APP_VERSION)

    def _on_update_check_failed(self, msg: str) -> None:
        self._refresh_update_status()
        if hasattr(self, "update_status"):
            self.update_status.setText(f"Update check failed: {msg.splitlines()[0] if msg else 'unknown'}")
        log.warning("update check failed: %s", msg.splitlines()[0] if msg else msg)

    # ------------------------------------------------------- patch-notes watch
    def _apply_patch_flags(self) -> None:
        """Copy the watch state onto the forecaster (0.7.7).

        Called after every training run (a new forecaster replaces the
        old one) and after every watch check. An expired flag applies
        nothing — is_patch_flagged() also checks the expiry, so a flag
        dies on its own even if the news page is unreachable for days.
        """
        state = self._patch_state
        fc = self.forecaster
        if state is not None and not state.is_expired():
            fc.patch_flagged = set(state.flagged_item_ids)
            fc.patch_flag_source = state.post_title
            fc.patch_flagged_until = state.expires_at
        else:
            fc.patch_flagged = set()
            fc.patch_flag_source = ""
            fc.patch_flagged_until = 0.0

    def _check_patch_notes(self) -> None:
        """Start a patch-notes check, at most once an hour (0.7.7)."""
        if self._patch_check_worker is not None and self._patch_check_worker.isRunning():
            return
        last = int(self.settings.value("patch_notes_last_check", 0) or 0)
        if last and time.time() - last < 3600:
            return
        if not getattr(self, "market", None) or not self.market.items:
            return  # no known item names to match against yet
        self.settings.setValue("patch_notes_last_check", int(time.time()))
        known_names: dict[str, list[str]] = {}
        for it in self.market.items:
            known_names.setdefault(it.name, []).append(it.item_id)
        self._patch_check_seq += 1
        worker = PatchNotesWorker(known_names, previous=self._patch_state, seq=self._patch_check_seq)
        self._patch_check_worker = worker
        worker.done.connect(self._on_patch_notes_checked)
        worker.failed.connect(self._on_patch_notes_check_failed)
        worker.start()

    def _on_patch_notes_checked(self, result) -> None:
        # ``result`` is (live state, unavailable). When the watch is
        # unavailable no listing could be read, so the previous flags
        # stay in place — an unreadable page must never clear live
        # flags. Otherwise None means the readable listings hold no
        # live flag (no post, or the old flag expired): clear them.
        state, unavailable = result
        self._patch_unavailable = bool(unavailable)
        self.settings.setValue("patch_notes_unavailable", self._patch_unavailable)
        if unavailable:
            log.info("patch-notes watch unavailable: keeping previous flags")
            if self._last_load_res is not None:
                self._refresh_diagnostics(self._last_load_res)
            return
        changed = (state is None) != (self._patch_state is None) or (
            state is not None and self._patch_state is not None
            and (state.post_url != self._patch_state.post_url
                 or state.flagged_item_ids != self._patch_state.flagged_item_ids))
        self._patch_state = state
        if state is None:
            self.settings.remove("patch_notes_state")
        else:
            self.settings.setValue("patch_notes_state", json.dumps(state.to_dict()))
        self._apply_patch_flags()
        if changed:
            log.info("patch-notes flags changed: %s",
                     "none" if state is None else f"{len(state.flagged_item_ids)} item(s) from {state.post_title!r}")
            if self._last_load_res is not None:
                self._refresh_kpis(self._last_load_res)
                self._refresh_diagnostics(self._last_load_res)
            try:
                self.refresh_advisor()
                self.refresh_plan()
            except Exception:
                log.exception("refreshing advisor/plan with new patch flags failed")

    def _on_patch_notes_check_failed(self, msg: str) -> None:
        # Silent by design (0.7.7): a listing being unreachable
        # must not nag, and the previous flags stay until they expire.
        log.warning("patch-notes check failed: %s", msg.splitlines()[0] if msg else msg)

    def _dismiss_update(self) -> None:
        if self._update_release is not None:
            self.settings.setValue("update_dismissed_version", self._update_release.tag)
        self.update_banner.hide()

    def _on_update_clicked(self) -> None:
        release = self._update_release
        if release is None:
            return
        packaged, _d, _e = install_info()
        if not packaged:
            QDesktopServices.openUrl(QUrl(release.html_url or RELEASES_URL))
            return
        if self._update_download_worker is not None and self._update_download_worker.isRunning():
            return
        stage = update_stage_dir()
        dest = stage / release.asset_name
        self.update_btn.setEnabled(False)
        self.update_dismiss.hide()
        self.update_label.setText(f"Downloading version {release.version}…")
        self.update_progress.setRange(0, 100)
        self.update_progress.setValue(0)
        self.update_progress.show()
        self._update_download_seq += 1
        worker = UpdateDownloadWorker(release.asset_url, str(dest), size=release.asset_size,
                                      seq=self._update_download_seq)
        self._update_download_worker = worker
        worker.progress.connect(self._on_update_download_progress)
        worker.done.connect(self._on_update_downloaded)
        worker.failed.connect(self._on_update_download_failed)
        worker.start()

    def _on_update_download_progress(self, done_bytes: int, total_bytes: int) -> None:
        if total_bytes:
            self.update_progress.setValue(min(100, int(100 * done_bytes / total_bytes)))
            self.update_label.setText(
                f"Downloading version {self._update_release.version}… "
                f"{done_bytes // 1_048_576} of {total_bytes // 1_048_576} MB")
        else:
            self.update_progress.setRange(0, 0)  # unknown size: busy indicator
            self.update_label.setText(
                f"Downloading version {self._update_release.version}… "
                f"{done_bytes // 1_048_576} MB")

    def _on_update_download_failed(self, msg: str) -> None:
        self.update_progress.hide()
        self.update_btn.setEnabled(True)
        self.update_dismiss.show()
        self.update_label.setText(
            f"Update download failed: {msg.splitlines()[0] if msg else 'unknown'} — "
            "your current version still works, try again later.")
        log.warning("update download failed: %s", msg)

    def _on_update_downloaded(self, path: str) -> None:
        """Archive downloaded and verified: extract, then install.
        Any failure here leaves the current install untouched."""
        release = self._update_release
        if release is None:
            return
        self.update_progress.setRange(0, 0)
        self.update_label.setText(f"Installing version {release.version}…")
        try:
            stage = update_stage_dir()
            new_dir = extract_archive(Path(path), stage / "stage")
        except Exception as exc:
            log.warning("update extract failed: %s", exc)
            self._on_update_download_failed(f"{type(exc).__name__}: {exc}")
            return
        packaged, install_dir, exe_path = install_info()
        if not packaged or install_dir is None or exe_path is None:
            self._on_update_download_failed("Not a packaged install")
            return
        if sys.platform == "win32":
            self._install_on_windows(new_dir, install_dir, exe_path)
        else:
            self._install_on_linux(new_dir, install_dir, exe_path)

    def _install_on_linux(self, new_dir: Path, install_dir: Path, exe_path: Path) -> None:
        """Run the swap under pkexec (one password prompt). The script
        relaunches the new version itself; this process quits once
        pkexec reports success."""
        from PySide6.QtCore import QProcess

        self._update_installing = True
        script = linux_install_script(new_dir, install_dir, exe_path)
        stage = update_stage_dir()
        stage.mkdir(parents=True, exist_ok=True)
        script_path = stage / "install-update.sh"
        script_path.write_text(script, encoding="utf-8")
        script_path.chmod(0o755)
        self._install_proc = QProcess(self)
        self._install_proc.finished.connect(self._on_linux_install_finished)
        self._install_proc.start("pkexec", ["sh", str(script_path)])
        if not self._install_proc.waitForStarted(5000):
            self._update_installing = False
            self._on_update_download_failed("Could not start pkexec — is it installed?")

    def _on_linux_install_finished(self, exit_code: int, _status) -> None:
        if exit_code != 0:
            self._update_installing = False
            err = bytes(self._install_proc.readAllStandardError()).decode("utf-8", "replace").strip()
            self._on_update_download_failed(
                f"Install failed ({err or 'pkexec refused'}) — the old version is still in place")
            return
        # The install script already relaunched the new version; this
        # process exits so the two do not run side by side.
        self._really_quit = True
        self._stop_workers()
        QApplication.quit()

    def _install_on_windows(self, new_dir: Path, install_dir: Path, exe_path: Path) -> None:
        """Write the swap helper and launch it detached, then quit:
        the helper waits for this process to exit before it touches
        the locked files."""
        from PySide6.QtCore import QProcess

        self._update_installing = True
        stage = update_stage_dir()
        stage.mkdir(parents=True, exist_ok=True)
        helper = stage / "install-update.bat"
        helper.write_text(
            windows_update_script(new_dir, install_dir, exe_path, os.getpid()),
            encoding="utf-8")
        if not QProcess.startDetached("cmd.exe", ["/c", str(helper)]):
            self._update_installing = False
            self._on_update_download_failed("Could not start the update helper")
            return
        self._really_quit = True
        self._stop_workers()
        QApplication.quit()

    def _on_failed(self, msg: str) -> None:
        self._load_watchdog.stop()
        if self.sender() is not None and self.sender() is not self.worker:
            log.info("ignoring failure from a stale load worker (a newer load is running)")
            return
        self._load_timed_out = False
        try:
            log.warning("market load failed: %s", msg)
            self._show_banner("Could not load prices: " + msg.split("\n")[0])
            # Status bar gets the first line only — the full traceback goes to
            # the log file, not the user's screen.
            self.statusBar().showMessage("Error: " + msg.split("\n")[0])
        except Exception:
            log.exception("market load failed and showing the error also failed")
        finally:
            self.refresh_btn.setEnabled(True)
            self.refresh_btn.setText("Refresh")

    def _on_loaded(self, res: LoadResult) -> None:
        self._load_watchdog.stop()
        if self.sender() is not None and self.sender() is not self.worker:
            log.info("ignoring result from a stale load worker (a newer load is running)")
            return
        self._load_timed_out = False
        try:
            self._apply_loaded(res)
        except Exception:
            # Previously an exception anywhere in the refresh below died
            # silently (Qt prints it to stderr, not the log file) and left
            # the UI half-updated with no banner. Log it and say so.
            log.exception("load #%d: prices loaded but showing them failed", getattr(res, "seq", 0))
            self._show_banner("Prices loaded, but showing them failed — try Refresh. Details are in the log.")
            self.statusBar().showMessage("Error showing loaded prices — try Refresh")
        finally:
            self.refresh_btn.setEnabled(True)
            self.refresh_btn.setText("Refresh")

    def _apply_loaded(self, res: LoadResult) -> None:
        self.refresh_btn.setEnabled(True)
        self.refresh_btn.setText("Refresh")
        self.market = res.market
        self.by_id = res.market.by_id
        self.by_name = {it.name: it for it in res.market.items}
        self.forecaster = res.forecaster
        self._last_load_res = res
        self.flips = res.flips
        # Suppress forecast-driven advice while rates are fallback estimates:
        # SELL NOW / HOLD on mispriced data would be worse than no advice.
        if res.market.rates_from_fallback:
            self.forecaster.report.useful = False
            self.forecaster.report.note = "Fallback Ex/Chaos rates — forecasts are info only until live rates return"
        self._update_completers()
        self._refresh_kpis(res)
        # Only refresh tabs that have actually been built (lazy tabs refresh
        # when first visited); the visible tab is always built.
        self.refresh_advisor()
        for refresh in (self.refresh_stash, self.refresh_flips, self.refresh_buy,
                        self.refresh_shopping, self.refresh_watchlist, self.refresh_ledger,
                        self.refresh_exchange, self.refresh_marketmap, self.refresh_portfolio):
            try:
                refresh()
            except AttributeError:
                pass
        self._refresh_diagnostics(res)
        for alert in check_watchlist(self.db, self.league, self.by_id):
            self.notify(alert.title, alert.message)
        if hasattr(self, "watch_table"):
            self.refresh_watchlist()
            self.refresh_alert_history()
        # Record net worth once per load (at most hourly, enforced in storage).
        try:
            nw = compute_net_worth(self.db.get_stash(self.league), self.by_id)
            self.db.record_net_worth(self.league, nw.holdings_ex, nw.sellable_ex, nw.protected_ex)
        except Exception:
            log.exception("net-worth recording failed")
        # 0.6.0: portfolio history, once per day at most (enforced in storage).
        try:
            rates = res.market.rates
            pf = value_portfolio(self.db.get_stash(self.league), self.by_id,
                                 rates.get("exalts_per_divine", 0.0))
            self.db.record_portfolio_history(self.league, pf.total_ex, pf.total_divine)
        except Exception:
            log.exception("portfolio history recording failed")
        # Data banner: say plainly what the user is looking at.
        parts = []
        if res.market.rates_from_fallback:
            parts.append("Warning: live Exalted/Chaos rates were unavailable. Prices use fallback rates and forecast signals are off.")
        if res.market.errors:
            parts.append(f"{len(res.market.errors)} categor{'y' if len(res.market.errors) == 1 else 'ies'} had problems: "
                         + "; ".join(res.market.errors[:3]))
        if res.market.dropped:
            parts.append(f"{res.market.dropped} malformed price lines were skipped.")
        if not res.cache_only and not res.market.from_network and res.last_fetch:
            age_min = int((time.time() - res.last_fetch) / 60)
            parts.append(f"Showing cached prices from {age_min} min ago — poe.ninja could not be reached.")
        if parts:
            self._show_banner(" ".join(parts))
        else:
            self._hide_banner()
        src = "live" if res.market.from_network else "cached"
        err = f" · {len(res.market.errors)} category errors" if res.market.errors else ""
        self.statusBar().showMessage(f"{len(res.market.items)} items loaded ({src}){err} · {res.stats['rows']:,} rows in local database · F5 refresh · double-click a row to add to stash")
        if res.cache_only and (not res.last_fetch or time.time() - res.last_fetch > CACHE_TTL_SECONDS):
            self.statusBar().showMessage(f"Showing cached prices from {self.k_sync.value.text()} · fetching fresh prices…")
            QTimer.singleShot(200, lambda: self.load_market(force=False))
        # 0.3.2: prices are shown already — train the model afterwards, on
        # its own thread. Training can no longer block or delay the load.
        self._start_ml_training(res.market.items, self.league)
        # 0.6.0: poe2scout cross-check on its own thread too — it must
        # never delay or block the load, and a failure changes nothing.
        self._start_scout_fetch()

    # ------------------------------------------------------------ poe2scout
    def _start_scout_fetch(self) -> None:
        if getattr(self, "_shutting_down", False):
            return
        if self._scout_worker and self._scout_worker.isRunning():
            return
        self._scout_seq += 1
        self._scout_failed = False
        self._scout_worker = ScoutWorker(self.league, seq=self._scout_seq)
        self._scout_worker.done.connect(self._on_scout_done)
        self._scout_worker.failed.connect(self._on_scout_failed)
        self._scout_worker.start()
        log.info("poe2scout fetch #%d started", self._scout_seq)

    def _on_scout_done(self, prices) -> None:
        if self.sender() is not None and self.sender() is not self._scout_worker:
            return
        self.scout_prices = dict(prices)
        self._scout_failed = False
        log.info("poe2scout fetch #%d applied: %d prices", self._scout_seq, len(prices))
        if self.selected_item:
            # Re-fill the detail panel so the poe2scout line updates.
            for rec in self.recs:
                if rec.item is self.selected_item:
                    self._show_detail(rec)
                    break

    def _on_scout_failed(self, msg: str) -> None:
        if self.sender() is not None and self.sender() is not self._scout_worker:
            return
        self._scout_failed = True
        log.warning("poe2scout fetch #%d failed — poe.ninja stays the source of truth: %s",
                    self._scout_seq, msg.split("\n")[0])
        if self.selected_item:
            for rec in self.recs:
                if rec.item is self.selected_item:
                    self._show_detail(rec)
                    break

    # ------------------------------------------------------------ ML training
    def _start_ml_training(self, items: list, league: str) -> None:
        """Start (or queue) background ML training for the loaded items."""
        if getattr(self, "_shutting_down", False):
            return  # teardown started: start no new worker (see _stop_workers)
        if not ml_enabled():
            log.info("ML training disabled (POE2_ML=off) — forecasts stay info-only")
            self.forecaster.report.note = "ML training disabled (POE2_ML=off) — forecasts are info only"
            self._refresh_kpis(self._last_load_res) if self._last_load_res else None
            return
        if self._ml_worker and self._ml_worker.isRunning():
            # A training run is already going; queue a retrain on the newest
            # items instead of running two trainings at once.
            self._ml_pending = True
            self._ml_pending_items = list(items)
            log.info("ML training already running — retrain queued for %d items", len(items))
            return
        self._ml_seq += 1
        self._ml_training = True
        self._ml_pending = False
        self._ml_worker = MLWorker(league, list(items), seq=self._ml_seq)
        self._ml_worker.trained.connect(self._on_model_trained)
        self._ml_worker.failed.connect(self._on_model_failed)
        self._ml_worker.start()
        self._ml_timeout.start(ML_TRAIN_TIMEOUT_SECONDS * 1000)
        log.info("ML training #%d started for %d items", self._ml_seq, len(items))

    def _on_ml_timeout(self) -> None:
        """Training has not reported back in ML_TRAIN_TIMEOUT_SECONDS.

        Prices are already loaded and the UI is usable; only forecasts stay
        info-only. The training thread is never killed (unsafe) — its late
        result is still accepted if it arrives.
        """
        if not self._ml_worker or not self._ml_worker.isRunning():
            return
        log.warning("ML training #%d timed out after %ds — forecasts stay info-only; "
                    "prices are already loaded", self._ml_seq, ML_TRAIN_TIMEOUT_SECONDS)
        self.statusBar().showMessage("Model training is taking a while — forecasts stay info-only for now.")

    def _on_model_trained(self, fc) -> None:
        self._ml_timeout.stop()
        if self.sender() is not None and self.sender() is not self._ml_worker:
            log.info("ignoring forecasts from a stale ML worker")
            return
        self._ml_training = False
        # Suppress forecast-driven advice while rates are fallback estimates.
        if self.market and self.market.rates_from_fallback:
            fc.report.useful = False
            fc.report.note = "Fallback Ex/Chaos rates — forecasts are info only until live rates return"
        self.forecaster = fc
        self._apply_patch_flags()
        if self._last_load_res is not None:
            self._last_load_res.forecaster = fc
            self._refresh_kpis(self._last_load_res)
            self._refresh_diagnostics(self._last_load_res)
        try:
            self.refresh_advisor()
        except Exception:
            log.exception("refreshing advisor with new forecasts failed")
        log.info("ML training #%d applied: trained=%s useful=%s samples=%d",
                 self._ml_seq, fc.report.trained, fc.report.useful, fc.report.samples)
        if self._ml_pending:
            items = self._ml_pending_items
            self._ml_pending = False
            self._ml_pending_items = []
            self._start_ml_training(items, self.league)

    def _on_model_failed(self, msg: str) -> None:
        self._ml_timeout.stop()
        if self.sender() is not None and self.sender() is not self._ml_worker:
            log.info("ignoring failure from a stale ML worker")
            return
        self._ml_training = False
        # A training failure must never take the prices down with it.
        self._ml_pending = False
        self._ml_pending_items = []
        log.warning("ML training #%d failed — forecasts stay info-only: %s", self._ml_seq, msg.split("\n")[0])
        self.forecaster.report.note = "Model training failed — forecasts are info only"
        if self._last_load_res is not None:
            self._refresh_kpis(self._last_load_res)
            self._refresh_diagnostics(self._last_load_res)
        self.statusBar().showMessage("Model training failed — forecasts are info only. Prices are loaded.")

    def _update_completers(self) -> None:
        names = sorted(self.by_name)
        if names == self._last_item_names:
            return  # item set unchanged — rebuilding three completers is wasteful
        self._last_item_names = names
        combos = [c for c in (getattr(self, "stash_item", None), getattr(self, "watch_item", None),
                              getattr(self, "shop_item", None), getattr(self, "sale_item", None)) if c is not None]
        for combo in combos:
            current = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(names)
            combo.setCurrentIndex(-1)
            combo.setEditText(current)
            comp = QCompleter(QStringListModel(names, combo), combo)
            comp.setCaseSensitivity(Qt.CaseInsensitive)
            comp.setFilterMode(Qt.MatchContains)
            combo.setCompleter(comp)
            combo.blockSignals(False)

    def _refresh_kpis(self, res: LoadResult) -> None:
        r = res.market.rates
        by_name = {it.name: it for it in res.market.items}
        div = by_name.get("Divine Orb")
        ch = by_name.get("Chaos Orb")
        div_chg = display_change_7d("Divine Orb", div.total_change_7d) if div else None
        ch_chg = display_change_7d("Chaos Orb", ch.total_change_7d) if ch else None
        self.k_div.set(f"{r['exalts_per_divine']:.0f} Ex", f"{r['chaos_per_divine']:.1f} Chaos",
                       sub=f"{div_chg:+.1f}% 7d" if div_chg is not None else "",
                       sub_color=GREEN if div_chg is not None and div_chg >= 2 else (RED if div_chg is not None and div_chg <= -2 else None))
        self.k_chaos.set(f"{r['exalts_per_chaos']:.1f} Ex",
                         sub=f"{ch_chg:+.1f}% 7d" if ch_chg is not None else "",
                         sub_color=GREEN if ch_chg is not None and ch_chg >= 2 else (RED if ch_chg is not None and ch_chg <= -2 else None))
        self.k_ex.set("1 Ex", sub="0.0% 7d")
        rep = res.forecaster.report
        # 0.4.0: ML is visibly secondary. The card says what the forecast
        # is and is not — "info only, not a prediction" — and names the
        # history behind it, instead of "Learning…" implying it will soon
        # be trustworthy. Rankings never depend on a useful forecast.
        days = rep.distinct_days
        hist_note = (f"{days} day(s) of local history" if days else "no local history yet — sparklines only")
        patch_note = ""
        if getattr(res.forecaster, "patch_flagged", None):
            patch_note = (f"\n{len(res.forecaster.patch_flagged)} item(s) named in the latest patch notes "
                          f"({res.forecaster.patch_flag_source}) — their forecasts are unreliable until the flag expires.")
        if rep.trained and rep.shock_day:
            # 0.7.7: the whole market repriced on the latest day. The
            # model did not see it coming, so the card says so instead
            # of showing the usual "+N% vs flat" as if nothing happened.
            self.k_model.set("Shock day",
                             f"{rep.note}\n{hist_note}. Rankings and sell order fall back to "
                             f"value × liquidity × drop realism today.{patch_note}",
                             GOLD, sub="forecasts unreliable")
        elif rep.useful:
            self.k_model.set(f"+{rep.improvement_pct:.0f}% vs flat",
                             rep.note + f"\n{hist_note}. Forecasts nudge rankings at most ±20% and never decide them alone." + patch_note,
                             GREEN, sub="info only")
        elif rep.trained:
            self.k_model.set("Info only",
                             rep.note + f"\n{hist_note}. The model has not beaten “price stays flat” yet; "
                             "rankings use value × liquidity × drop realism instead.", MUTED,
                             sub="not a prediction")
        elif self._ml_training:
            self.k_model.set("Info only",
                             "Training model in background — prices are already loaded. "
                             "Forecasts will be info only until the model proves itself.", MUTED,
                             sub="training…")
        else:
            self.k_model.set("Info only", rep.note + f"\n{hist_note}.", MUTED, sub="not a prediction")
        st = res.stats
        days = st["span_hours"] / 24
        # The row count used to ride on this card as a tooltip, which
        # rendered as a floating gold box over the tab bar. It lives in
        # the status bar now; the card carries no tooltip at all.
        self.k_hist.set(f"{st['pulls']} pull{'' if st['pulls'] == 1 else 's'} · {days:.1f} d")
        if res.last_fetch:
            age = int((time.time() - res.last_fetch) / 60)
            self.k_sync.set(f"{age} min ago" if age else "just now",
                            datetime.datetime.fromtimestamp(res.last_fetch).strftime("%Y-%m-%d %H:%M"))
        self._refresh_goal_kpi()

    def _goal_ex(self) -> float:
        rates = self.market.rates if self.market else {}
        return goal_in_exalts(self.goal_curr.currentText(), self.goal_spin.value(), rates)

    def _refresh_goal_kpi(self) -> None:
        if not self.market:
            return
        g = self._goal_ex()
        self.k_goal.set(f"{g:.0f} Ex", f"{self.goal_spin.value():.0f} {self.goal_curr.currentText()}")

    def _refresh_diagnostics(self, res: LoadResult) -> None:
        rep, st = res.forecaster.report, res.stats
        verdict = (f"<span style='color:{GREEN}'>✔ Model beats the flat baseline — forecasts are used in rankings.</span>"
                   if rep.useful else
                   f"<span style='color:{GOLD}'>⚠ Model does not beat “price stays flat” yet. Forecasts are shown "
                   f"for information only and do not affect rankings or sell order.</span>")
        # 0.7.7: shock days and patch-notes flags, stated plainly next
        # to the verdict so a forecast is never read as more certain
        # than the day behind it.
        shock_row = ""
        if rep.shock_day:
            shock_row = (f"<tr><td style='color:{MUTED}'>Market shock (latest day)</td>"
                         f"<td>Yes — median liquid move {rep.shock_score * 100:.0f}%, "
                         f"{rep.shock_share * 100:.0f}% of liquid items moved more than 25%. "
                         f"Forecasts are unreliable today; rankings and sell order fall back to "
                         f"liquidity only.</td></tr>")
        else:
            shock_row = (f"<tr><td style='color:{MUTED}'>Market shock (latest day)</td>"
                         f"<td>No — median liquid move {rep.shock_score * 100:.0f}%.</td></tr>")
        if rep.shock_folds_skipped:
            shock_row += (f"<tr><td style='color:{MUTED}'>Shock days skipped in validation</td>"
                          f"<td>{rep.shock_folds_skipped} — shock days are left out of the walk-forward "
                          f"gate, which only judges ordinary days.</td></tr>")
        patch_row = ""
        state = self._patch_state
        if state is not None and not state.is_expired():
            until = datetime.datetime.fromtimestamp(state.expires_at).strftime("%d %b %H:%M")
            patch_row = (f"<tr><td style='color:{MUTED}'>Patch notes</td>"
                         f"<td>{len(state.flagged_item_ids)} item(s) named in “{state.post_title}” — "
                         f"their forecasts are unreliable until {until}. Matching is by whole item name "
                         f"only, so some mentions are missed, and hotfixes often ship with no notes at all.</td></tr>")
        elif getattr(self, "_patch_unavailable", False):
            patch_row = (f"<tr><td style='color:{MUTED}'>Patch notes</td>"
                         f"<td>Watch unavailable — the official patch-notes forum is a JavaScript page "
                         f"this app cannot read, so no items are flagged from patch notes. "
                         f"Market-shock detection is the safety net.</td></tr>")
        else:
            patch_row = (f"<tr><td style='color:{MUTED}'>Patch notes</td>"
                         f"<td>No items flagged — no patch-notes post found, or the last flag expired.</td></tr>")
        fold_rows = "".join(
            f"<tr><td style='color:{MUTED}'>Fold {i + 1} error (model / flat)</td>"
            f"<td>{m * 100:.2f}% / {n * 100:.2f}%</td></tr>"
            for i, (m, n) in enumerate(rep.fold_maes)
        )
        self.diag.setText(
            f"<p>{verdict}</p>"
            f"<p style='color:{MUTED}'>Confidence: <b>{rep.confidence}</b> — {rep.confidence_note}</p>"
            f"<table cellspacing='6'>"
            f"<tr><td style='color:{MUTED}'>Training samples</td><td>{rep.samples}</td></tr>"
            f"<tr><td style='color:{MUTED}'>Walk-forward days tested</td><td>{len(rep.fold_gains)} "
            f"(newest first: {' / '.join(f'{g:+.1f}%' for g in rep.fold_gains) or '—'})</td></tr>"
            f"<tr><td style='color:{MUTED}'>Required to activate</td><td>avg ≥ +3% and every day ≥ −1%</td></tr>"
            f"<tr><td style='color:{MUTED}'>Forecast shrink factor</td><td>×{rep.shrink:.2f} (chosen by validation)</td></tr>"
            f"<tr><td style='color:{MUTED}'>Model error, latest day</td><td>{rep.mae_model*100:.2f}% per day</td></tr>"
            f"<tr><td style='color:{MUTED}'>Flat-baseline error</td><td>{rep.mae_naive*100:.2f}% per day</td></tr>"
            f"{fold_rows}"
            f"<tr><td style='color:{MUTED}'>Direction accuracy</td><td>{rep.direction_acc*100:.0f}% (moves &gt; 2%)</td></tr>"
            f"<tr><td style='color:{MUTED}'>Items using your own history</td><td>{rep.local_history_items} (need ≥ 8 days each)</td></tr>"
            f"<tr><td style='color:{MUTED}'>Longest local history</td><td>{rep.distinct_days} days</td></tr>"
            f"<tr><td style='color:{MUTED}'>Local snapshots</td><td>{st['pulls']} pull{'' if st['pulls'] == 1 else 's'} over {st['span_hours']/24:.1f} days</td></tr>"
            f"{shock_row}"
            f"{patch_row}"
            f"</table>"
            f"<p style='color:{MUTED}'>How it works: a gradient-boosted model learns next-day returns from the last 3 daily "
            f"returns, volatility, trade volume and price level. It is validated walk-forward on the last few days "
            f"(each test day is never seen in training). "
            f"Install the background collector so the model can learn from weeks of your own data instead of only "
            f"poe.ninja's 7-day sparklines.</p>"
            f"<p style='color:{MUTED}'>Limits: the model predicts from price history only. It cannot foresee a patch, a "
            f"balance change, or a build going viral. When the whole market moves together in one day, that day is "
            f"flagged as a shock and its forecasts are not used; when GGG's patch notes name an item, that item's "
            f"forecast is unreliable until the flag expires. The walk-forward gate re-checks the model every day, "
            f"and it deactivates itself if it stops beating “price stays flat”.</p>"
        )

    # --------------------------------------------------------- context changes
    def _stage(self) -> str:
        """Full stage name for the selected stage (the drop-rule key).

        The combo shows the short display name; its item data is the
        full name, so this never returns a shortened name."""
        data = self.act_combo.currentData()
        return data if isinstance(data, str) else self.act_combo.currentText()

    def _on_context_changed(self, *_):
        # 0.4.0: debounced — dragging the Level spinbox used to rebuild
        # the Advisor table on every single step. Coalesce rapid changes
        # into one refresh 250ms after the last one.
        if not hasattr(self, "_ctx_timer"):
            self._ctx_timer = QTimer(self)
            self._ctx_timer.setSingleShot(True)
            self._ctx_timer.timeout.connect(self._apply_context_change)
        self._ctx_timer.start(250)

    def _apply_context_change(self) -> None:
        self._refresh_goal_kpi()
        self.refresh_advisor()
        self.refresh_plan()

    def _focus_search(self) -> None:
        self.tabs.setCurrentIndex(0)
        self.adv_search.setFocus()
        self.adv_search.selectAll()

    # ---------------------------------------------------------------- advisor
    def _on_adv_filter_changed(self, *_):
        # A hand-changed filter ends the Market Map force-include:
        # the table goes back to showing exactly what the filters say.
        self._adv_include_item_id = None
        self.refresh_advisor()

    def refresh_advisor(self, *_):
        if not self.market:
            return
        self.adv_view._empty_hint.set_text("No items match your stage, category or search.")
        # 0.5.2: stash Keep amounts are the single source of truth for
        # the KEEP tag on items the player marked Keep; the curated
        # list in domain/keep.py covers the rest.
        keep_by_item = {e.item_id: e.keep_qty for e in self.db.get_stash(self.league) if e.keep_qty > 0}
        recs = rank_for_stage(
            self.market.items, self.forecaster, self._stage(), self.level_spin.value(),
            self.goal_curr.currentText(), self.goal_spin.value(), self.market.rates,
            self.adv_cat.currentText(), self.adv_search.text(),
            keep_by_item=keep_by_item,
            include_item_id=self._adv_include_item_id,
        )
        if self.adv_liquid.isChecked():
            recs = [r for r in recs if r.liquidity >= 12]
        if self.adv_keep_only.isChecked():
            recs = [r for r in recs if r.keep_note]
        self.recs = recs[:200]
        if self._adv_include_item_id and all(
                r.item.item_id != self._adv_include_item_id for r in self.recs):
            # Explicitly opened item ranked past the 200-row cap
            # (score 0 when it cannot drop at this stage yet): keep
            # its row anyway, at the end.
            forced = [r for r in recs if r.item.item_id == self._adv_include_item_id]
            self.recs = self.recs + forced[:1]
        rows = []
        for i, rec in enumerate(self.recs, 1):
            it = rec.item
            tip = f"{it.category} · {rec.farm_line}\n{rec.where}"
            if rec.keep_note:
                tip += f"\nKEEP — {rec.keep_note}"
            row: dict = {
                "rank": i, "name": it.name, "category": it.category, "action": rec.action,
                "ex": it.exalt_value, "chaos": it.chaos_value, "spark": it.sparkline, "_spark_sort": it.total_change_7d,
                "chg": display_change_7d(it.name, it.total_change_7d), "fc": rec.forecast_pct, "liq": rec.liquidity, "units": rec.units_for_goal,
                "keep": "KEEP" if rec.keep_note else "", "vol": it.volume_divine,
                "_icon": it.image_url, "_obj": rec, "_bold": i <= 3,
                # 0.4.0: the tooltip explains the rank in one line
                # (value × liquidity × drop realism) and says where it drops.
                "_tip": tip,
            }
            # 0.9.0: the Fcst cell carries its own tooltip with the 80%
            # range (same condition as the detail panel: active model,
            # item not patch-flagged). The RowModel shows a _tip_<key>
            # value for that column instead of the row tip.
            if self.forecaster.report.forecasts_active and not self.forecaster.is_patch_flagged(it.item_id):
                lo, hi = self.forecaster.forecast_interval_pct(it.item_id)
                row["_tip_fc"] = (f"Forecast {rec.forecast_pct:+.1f}% — 80% range "
                                  f"{lo:+.1f}% to {hi:+.1f}% (from walk-forward misses)")
            rows.append(row)
        # 0.4.0 smoothness: a refresh used to reset the whole model, so
        # the table jumped to the top and lost the selection on every
        # load. When the item set is unchanged, update in place; otherwise
        # rebuild but restore the scroll position and the selected item.
        bar = self.adv_view.verticalScrollBar()
        scroll_pos = bar.value() if bar is not None else 0
        selected_name = self.selected_item.name if self.selected_item else None
        if not self.adv_model.update_rows(rows, key="name"):
            self.adv_model.set_rows(rows)
            self.adv_view.sortByColumn(0, Qt.AscendingOrder)
        if bar is not None:
            bar.setValue(scroll_pos)
        self._update_adv_hint()
        if selected_name:
            for r, rec in enumerate(self.recs):
                if rec.item.name == selected_name:
                    self.adv_view.selectRow(r)
                    break
        elif self.recs:
            self.adv_view.selectRow(0)
        self._refresh_movers()

    def _refresh_movers(self) -> None:
        """Top 5 liquid risers and fallers by 24h change.

        24h, not 7d: the league is 9 days old and the 7d window covers
        launch week, when the whole market repriced by hundreds of
        percent — 7d movers were thin uniques at +3020% and -95%. The
        24h change comes from the last two sparkline points. Items that
        fail the liquidity bar are hidden, never padded in to reach 5.
        """
        if not self.market or not hasattr(self, "movers_rising"):
            return
        rising, falling, hidden = liquid_movers(self.market.items)
        self._movers_items = (rising, falling)
        for cells, items in ((self.movers_rising, rising), (self.movers_falling, falling)):
            for i, (_icon, cell) in enumerate(cells):
                if i < len(items):
                    it = items[i]
                    cell.setText(f"{it.name}\n{fmt_ex(it.exalt_value)} Ex ({change_24h(it.sparkline):+.1f}%)")
                else:
                    cell.setText("—")
        self._refresh_mover_icons()
        if hasattr(self, "movers_trend"):
            if rising:
                top = rising[0]
                chg = change_24h(top.sparkline)
                self.movers_trend.setText(
                    f"Trend: 1 {top.name} → {fmt_ex(top.exalt_value)} Ex ({chg:+.1f}% in 24h) · "
                    f"{hidden} thinly traded entries hidden")
            elif falling:
                self.movers_trend.setText(f"{hidden} thinly traded entries hidden")
            else:
                self.movers_trend.setText("No liquid movers yet — not enough history.")
        self._refresh_hot()

    def _refresh_hot(self) -> None:
        """Hot items: trading at >= 2x their usual volume (the spike
        ratio the model already computes in forecaster.volume_spike).
        Top 5 by spike multiple, with the 24h direction and whether
        the forecast was halved for the spike. Runs with the movers,
        so it refreshes on load and again when training lands."""
        if not self.market or not hasattr(self, "hot_rows"):
            return
        by_id = self.market.by_id
        hot = sorted(
            ((ratio, by_id[iid]) for iid, ratio in self.forecaster.volume_spike.items()
             if ratio >= SPIKE_THRESHOLD and iid in by_id),
            key=lambda t: t[0], reverse=True)[:5]
        self.hot_empty.setVisible(not hot)
        for i, (cell, icon, text) in enumerate(self.hot_rows):
            cell.setVisible(i < len(hot))
            if i >= len(hot):
                continue
            ratio, it = hot[i]
            chg = change_24h(it.sparkline)
            chg_txt = f" ({chg:+.1f}% in 24h)" if chg is not None else ""
            halved = " · forecast halved" if self.forecaster.report.forecasts_active else ""
            text.setText(f"{it.name} — {ratio:.1f}× usual volume{chg_txt}{halved}")
            self._set_icon_label(icon, it)

    def _advisor_hint_text(self) -> str:
        useful = self.forecaster.report.useful
        text = (f"Best things to farm & sell at <b>{self._stage()}</b>, ranked by value × liquidity × "
                f"drop realism (hover a row for the breakdown). "
                + ("Forecasts are active, info only." if useful else "Forecast is info only. Rankings do not use it.")
                + " KEEP = worth keeping, sell only the surplus.")
        section, _order = self.adv_view.horizontalHeader().sortIndicatorSection(), self.adv_view.horizontalHeader().sortIndicatorOrder()
        if section != 0:
            title = self.adv_model.cols[section].title
            text += (f" Sorted by {title} — # is the position in this sort, "
                     f"not the overall rank (overall rank is by value × liquidity).")
        return text

    def _update_adv_hint(self) -> None:
        if hasattr(self, "adv_hint") and self.market:
            self.adv_hint.setText(self._advisor_hint_text())

    def _on_adv_sort_changed(self, *_args) -> None:
        # Sorting by Signal used to leave ranks reading 11, 12, 13, 23, 27 …
        # with no explanation. # now shows position in the current sort
        # (RankDelegate) and the hint says so.
        self._update_adv_hint()

    def _toggle_adv_details(self, show: bool) -> None:
        self.adv_detail.setVisible(show)
        if show and hasattr(self, "adv_split"):
            # Reopen at a sensible width instead of the collapsed minimum.
            sizes = self.adv_split.sizes()
            if sizes and sizes[1] < 280:
                self.adv_split.setSizes([sizes[0] + sizes[1] - 340, 340])

    def _on_adv_selected(self, *_):
        idx = self.adv_view.selectionModel().selectedRows()
        if not idx:
            return
        rec: Recommendation = self.adv_proxy.data(idx[0], OBJ_ROLE)
        if rec:
            self._show_detail(rec)

    def _show_detail(self, rec: Recommendation) -> None:
        it = rec.item
        self.selected_item = it
        self.det_name.setText(it.name)
        icon = self.icons.get(it.image_url)
        self.det_icon.setPixmap(icon.pixmap(52, 52) if icon else self.windowIcon().pixmap(52, 52))
        self.det_price.setText(f"{fmt_ex(it.exalt_value)} Ex")
        fc_color = GREEN if rec.forecast_pct >= 2 else (RED if rec.forecast_pct <= -2 else "#e6dfd3")
        chg7 = display_change_7d(it.name, it.total_change_7d)
        ch_color = GREEN if chg7 >= 0 else RED
        f = self.det_fields
        f["Chaos"].setText(fmt_ex(it.chaos_value))
        f["Signal"].setText(rec.action)
        # 0.5.2: keep advice in the detail panel, same note as the
        # table's KEEP tag; "—" when the item is not worth keeping.
        f["Keep"].setText(rec.keep_note or "—")
        # 0.3.3: was "217,829 Divine traded" — the row label already says
        # "24h volume", so the unit alone is enough and it fits the panel.
        f["24h volume"].setText((f"{it.volume_divine:,.0f}" if it.volume_divine >= 100 else f"{it.volume_divine:.2f}") + " Divine")
        f["Liquidity"].setText(f"{rec.liquidity:.0f} / 100")
        note = "" if self.forecaster.report.useful else "  (info only)"
        # 0.7.7: say why a forecast is weak — a volume spike halves it,
        # a patch-notes mention makes it unreliable outright.
        if self.forecaster.is_patch_flagged(it.item_id):
            note += f" — named in “{self.forecaster.patch_flag_source}”, forecast unreliable"
        spike = self.forecaster.volume_spike.get(it.item_id, 1.0)
        if spike >= SPIKE_THRESHOLD:
            note += f" — volume {spike:.1f}× its usual level, forecast halved"
        # 0.9.0: the 80% range from walk-forward residuals (PR #30
        # computed it, nothing showed it). Only when the forecast is
        # actually driving anything: an active model and an item the
        # patch watch did not flag. Info-only forecasts get no range —
        # a range around a number nobody should act on reads as a
        # prediction.
        if self.forecaster.report.forecasts_active and not self.forecaster.is_patch_flagged(it.item_id):
            lo, hi = self.forecaster.forecast_interval_pct(it.item_id)
            note += f" · 80% range {lo:+.1f}% to {hi:+.1f}%"
        f["Forecast 24h"].setText(f"<span style='color:{fc_color}'>{rec.forecast_pct:+.1f}%</span>{note}")
        f["7 days"].setText(f"<span style='color:{ch_color}'>{chg7:+.1f}%</span>")
        # 0.6.0: poe2scout cross-check (currency + uniques since 0.9.0).
        # poe.ninja stays the price used everywhere; this line only shows
        # what the second source says, or that it has no price for the item.
        if it.name in self.scout_prices:
            scout_ex = self.scout_prices[it.name]
            diff = (scout_ex - it.exalt_value) / it.exalt_value * 100.0 if it.exalt_value > 0 else 0.0
            f["poe2scout"].setText(f"{fmt_ex(scout_ex)} Ex ({diff:+.1f}% vs poe.ninja)")
        elif self._scout_failed:
            f["poe2scout"].setText("unavailable — poe.ninja is the price used")
        elif self._scout_worker is not None and self._scout_worker.isRunning():
            f["poe2scout"].setText("loading…")
        else:
            f["poe2scout"].setText("no price for this item")
        f["Sell for goal"].setText(f"{rec.units_for_goal:.1f}× to reach {self._goal_ex():.0f} Ex")
        # 0.4.0: per-act location — "Act 2 (Lv 17–32) · Drop (Act 2+)
        # (estimate)" — from act_mapper.where_to_get, which already
        # appends "(estimate)" and says Unknown when the source is unknown.
        hint = rec.where or rec.source_hint
        f["Where to get"].setText(hint if hint.endswith("(estimate)") else hint + " (estimate)")
        self._show_detail_chart(it)

    def _on_detail_range_changed(self, *_):
        if self.selected_item:
            self._show_detail_chart(self.selected_item)

    def _show_detail_chart(self, it: MarketItem) -> None:
        days = {"7 days": 7, "30 days": 30, "All history": None}[self.det_range.currentText()]
        history = self.db.get_item_history(self.league, it.item_id)
        # 0.6.0: daily closes + indicators once an item has 8 distinct
        # days of local history (snapshots + backfill). With fewer days
        # the indicators would be noise, so the plain sparkline stays.
        backfill = self.db.get_backfill_closes(self.league).get(it.item_id, {})
        distinct_days = len({datetime.date.fromtimestamp(ts).isoformat() for ts, _ in history}
                            | set(backfill))
        if distinct_days >= INDICATOR_MIN_DAYS:
            exalt_div = self.market.rates["exalt_div"] if self.market else 0.0
            closes_ex = {day: (pv / exalt_div if exalt_div > 0 else pv) for day, pv in backfill.items()}
            closes = build_daily_closes(history, closes_ex)
            if len(closes) >= INDICATOR_MIN_DAYS:
                close_vals = [v for _, v in closes]
                ma = [(closes[i][0], v) for i, v in moving_average(close_vals)]
                upper, lower = bollinger(close_vals)
                boll = ([(closes[i][0], v) for i, v in upper],
                        [(closes[i][0], v) for i, v in lower])
                self.det_chart.show_daily(closes, ma=ma, bollinger=boll)
                rsi_v = rsi(close_vals)
                ma_v = ma[-1][1] if ma else None
                self.det_indicators.setText(
                    f"Moving average (5d): {fmt_ex(ma_v)} Ex · "
                    f"Bollinger: {fmt_ex(boll[1][-1][1])} – {fmt_ex(boll[0][-1][1])} Ex · "
                    f"RSI (7d): {rsi_label(rsi_v)} — from {len(closes)} days of your own history.")
                return
        self.det_indicators.setText(
            f"Only {distinct_days} day(s) of local history — the line chart and indicators need 8 days. "
            "Showing the 7-day sparkline.")
        self.det_chart.show_item(it.name, it.exalt_value, it.sparkline, history, days=days)

    def _add_selected_to_stash(self) -> None:
        if not self.selected_item:
            return
        qty, ok = QInputDialog.getInt(self, "Add to stash", f"How many {self.selected_item.name}?", 1, 1, 100000)
        if ok:
            self.db.add_to_stash(self.league, self.selected_item.item_id, self.selected_item.name, qty)
            self.refresh_stash()
            self.statusBar().showMessage(f"Added {qty}× {self.selected_item.name} to your stash")

    # ------------------------------------------------------------------ stash
    def _stash_add_clicked(self) -> None:
        name = self.stash_item.currentText().strip()
        it = self.by_name.get(name) or next((i for i in self.by_name.values() if i.name.lower() == name.lower()), None)
        if not it:
            self.statusBar().showMessage(f"Unknown item: {name!r} - pick one from the list")
            return
        self.db.add_to_stash(self.league, it.item_id, it.name, self.stash_qty.value())
        self.stash_item.setEditText("")
        self.stash_qty.setValue(1)
        self.refresh_stash()

    def _on_stash_sort(self, col: int) -> None:
        """Header click: sort by that column, click again to reverse.

        Column 6 is the × button — not sortable. Numeric columns sort
        descending on first click (highest Total / Qty first is what a
        seller wants); Item sorts A–Z first. The sell plan is untouched:
        its order is the plan, not a sort.
        """
        if col == 6:
            return
        if col == self._stash_sort_col:
            self._stash_sort_order = (Qt.DescendingOrder if self._stash_sort_order == Qt.AscendingOrder
                                      else Qt.AscendingOrder)
        elif col == 0:
            self._stash_sort_col, self._stash_sort_order = col, Qt.AscendingOrder
        else:
            self._stash_sort_col, self._stash_sort_order = col, Qt.DescendingOrder
        self.refresh_stash()

    def refresh_stash(self) -> None:
        entries = self.db.get_stash(self.league)
        prices = {iid: (it.exalt_value if it else 0.0) for iid, it in self.by_id.items()}
        forecasts = {iid: self.forecaster.forecast_pct(iid) for iid in self.by_id}
        entries = sort_stash_entries(entries, prices, forecasts,
                                     self._stash_sort_col, self._stash_sort_order)
        self._stash_entries = entries
        self.stash_table.horizontalHeader().setSortIndicator(self._stash_sort_col, self._stash_sort_order)
        self._stash_loading = True
        t = self.stash_table
        _stash_bar = t.verticalScrollBar()
        _stash_pos = _stash_bar.value() if _stash_bar is not None else 0
        t.setUpdatesEnabled(False)
        t.setRowCount(0)  # drop old cell widgets first so stale ones are never painted over row 0
        t.setRowCount(len(entries))
        for r, e in enumerate(entries):
            it = self.by_id.get(e.item_id)
            name_item = QTableWidgetItem(e.name)
            if it:
                icon = self.icons.get(it.image_url)
                if icon:
                    name_item.setIcon(icon)
            t.setItem(r, 0, name_item)
            qty = QSpinBox()
            qty.setRange(0, 100000)
            qty.setValue(e.qty)
            keep = QSpinBox()
            keep.setRange(0, 100000)
            keep.setValue(e.keep_qty)
            keep.setToolTip("Units protected from the sell plan (needed for your build)")
            for sp in (qty, keep):
                sp.valueChanged.connect(lambda _=0, iid=e.item_id, nm=e.name, q=qty, k=keep: self._stash_edit(iid, nm, q, k))
            t.setCellWidget(r, 1, qty)
            t.setCellWidget(r, 2, keep)
            each = it.exalt_value if it else 0.0
            for c, text in ((3, fmt_ex(each) if it else "no price"), (4, fmt_ex(each * e.qty) if it else "—")):
                cell = QTableWidgetItem(text)
                cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                t.setItem(r, c, cell)
            fc = self.forecaster.forecast_pct(e.item_id) if it else 0.0
            fcell = QTableWidgetItem(fmt_pct(fc) if it else "")
            fcell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            c = pct_color(fc)
            if c:
                fcell.setForeground(QColor(c))
            t.setItem(r, 5, fcell)
            rm = QPushButton("×")
            rm.setAccessibleName("Remove item")
            rm.setObjectName("Danger")
            rm.setFixedWidth(34)
            rm.setStyleSheet("padding: 0px; min-height: 0px;")
            rm.setToolTip("Remove from stash")
            rm.clicked.connect(lambda _=False, iid=e.item_id: (self.db.delete_stash(self.league, iid), self.refresh_stash()))
            t.setCellWidget(r, 6, rm)
        self._stash_loading = False
        t.setUpdatesEnabled(True)
        fit_column_widths(t)
        if _stash_bar is not None:
            _stash_bar.setValue(_stash_pos)
        self.refresh_plan()

    def _stash_edit(self, item_id: str, name: str, qty_w: QSpinBox, keep_w: QSpinBox) -> None:
        if self._stash_loading:
            return
        self.db.upsert_stash(self.league, item_id, name, qty_w.value(), keep_w.value())
        it = self.by_id.get(item_id)
        for r in range(self.stash_table.rowCount()):
            if self.stash_table.cellWidget(r, 1) is qty_w and it:
                self.stash_table.item(r, 4).setText(fmt_ex(it.exalt_value * qty_w.value()))
        self.refresh_plan()
        # 0.5.2: a Keep change is also an Advisor KEEP tag change.
        if hasattr(self, "adv_keep_only"):
            self.refresh_advisor()

    def _suggest_keep(self) -> None:
        reserves = {
            "Blacksmith's Whetstone": 10,
            "Armourer's Scrap": 10,
            "Artificer's Orb": 4,
            "Gemcutter's Prism": 4,
            "Glassblower's Bauble": 4,
            "Orb of Transmutation": 5,
            "Orb of Augmentation": 5,
            "Regal Orb": 3,
            "Orb of Alchemy": 3,
            "Vaal Orb": 2,
            "Greater Jeweller's Orb": 1,
        }
        keep_by_item = {e.item_id: reserves[e.name] for e in self.db.get_stash(self.league) if reserves.get(e.name)}
        updated = self.db.set_keep_many(self.league, keep_by_item)
        self.refresh_stash()
        if hasattr(self, "adv_keep_only"):
            self.refresh_advisor()
        self.statusBar().showMessage(f"Applied suggested Keep reserves to {updated} crafting items")

    def _reset_keep(self) -> None:
        self.db.reset_keep(self.league)
        self.refresh_stash()
        if hasattr(self, "adv_keep_only"):
            self.refresh_advisor()
        self.statusBar().showMessage("Reset all Keep amounts to 0")

    def _filter_table(self, table, query: str) -> None:
        q = query.strip().lower()
        for r in range(table.rowCount()):
            item = table.item(r, 0)
            name = item.text().lower() if item else ""
            table.setRowHidden(r, bool(q and q not in name))

    def _filter_stash(self, text: str) -> None:
        self._filter_table(self.stash_table, text)

    def _export_file(self, title: str, default_name: str, rows, fields) -> None:
        from pathlib import Path

        path, _ = QFileDialog.getSaveFileName(
            self, title, default_name, "CSV (*.csv);;JSON (*.json)")
        if not path:
            return
        try:
            export_rows(Path(path), rows, fields)
            self.statusBar().showMessage(f"Exported to {path}")
        except OSError as exc:
            QMessageBox.warning(self, "Export failed", f"Could not write {path}: {exc}")

    def _export_stash(self) -> None:
        if not self.market:
            self.statusBar().showMessage("Load prices first, then export.")
            return
        rows, fields = stash_rows(self.db.get_stash(self.league), self.by_id)
        self._export_file("Export stash", "stash.csv", rows, fields)

    def _export_sell_plan(self) -> None:
        if not self.market:
            self.statusBar().showMessage("Load prices first, then export.")
            return
        plan = plan_sales(self.db.get_stash(self.league), self.by_id, self.forecaster, self._goal_ex())
        rows, fields = sell_plan_rows(plan)
        self._export_file("Export sell plan", "sell-plan.csv", rows, fields)

    def _export_flips(self) -> None:
        rows, fields = flip_rows(self.flips)
        self._export_file("Export flips", "flips.csv", rows, fields)

    def refresh_plan(self) -> None:
        if not self.market or not hasattr(self, "k_hold"):
            return  # stash tab not built yet (lazy tab) — it refreshes on first visit
        goal = self._goal_ex()
        nw = compute_net_worth(self.db.get_stash(self.league), self.by_id)
        plan = plan_sales(self.db.get_stash(self.league), self.by_id, self.forecaster, goal)
        if hasattr(self, "nw_label"):
            top = ", ".join(f"{c}: {fmt_ex(v)} Ex" for c, v in list(nw.by_category.items())[:3])
            self.nw_label.setText(
                f"Net worth: {fmt_ex(nw.holdings_ex)} Ex total "
                f"({fmt_ex(nw.sellable_ex)} sellable, {fmt_ex(nw.protected_ex)} kept)"
                + (f" — {top}" if top else ""))
            hist = self.db.get_net_worth_history(self.league, limit=5)
            if len(hist) >= 2:
                first, last = hist[-1][1], hist[0][1]
                change = last - first
                self.nw_hist_label.setText(
                    f"Net worth history: {fmt_ex(first)} → {fmt_ex(last)} Ex "
                    f"({change:+.1f} Ex over {len(hist)} recorded points)")
            else:
                self.nw_hist_label.setText("Net worth history: not enough points yet — it builds up as you use the app.")
        self.k_hold.set(f"{fmt_ex(plan.holdings_ex)} Ex")
        self.k_sell.set(f"{fmt_ex(plan.sellable_ex)} Ex")
        self.k_prot.set(f"{fmt_ex(plan.protected_ex)} Ex")
        self.plan_title.setText(f"To reach <b>{goal:.0f} Exalts</b> "
                                f"({self.goal_spin.value():.0f} {self.goal_curr.currentText()}), sell in this order:")
        self.plan_model.set_rows([
            {"step": i, "qty": s.qty, "name": s.item.name, "ex": s.total_ex, "why": s.reason,
             "_icon": s.item.image_url, "_obj": s}
            for i, s in enumerate(plan.steps, 1)
        ])
        if not plan.steps and plan.holdings_ex == 0:
            self.plan_result.setText(f"<span style='color:{MUTED}'>Add items on the left to get a sell plan.</span>")
            return
        if plan.shortfall_ex <= 0:
            msg = f"<span style='color:{GREEN}'>✔ Goal reached — this plan raises {fmt_ex(plan.planned_ex)} Ex.</span>"
        else:
            farm = [r.item.name for r in self.recs[:3]]
            msg = (f"<span style='color:{RED}'>Short by {fmt_ex(plan.shortfall_ex)} Ex</span> after selling everything "
                   f"not marked “Keep”.<br>Best to farm at your stage: <b>{', '.join(farm)}</b>")
        if plan.unpriced:
            msg += f"<br><span style='color:{MUTED}'>No price for: {', '.join(plan.unpriced)}</span>"
        self.plan_result.setText(msg)

    def _flip_thresholds(self) -> tuple[float, float, float, float]:
        """(min profit Ex, min ROI %, min liquidity, min volume Divine/day).

        Settings tab values win when the tab exists; otherwise the
        config defaults. The Flips tab's quick Min-profit box writes
        through to the same setting, so the two never disagree.
        """
        s = self.settings
        return (
            float(s.value("flip_min_profit", FLIP_MIN_PROFIT_EX)),
            float(s.value("flip_min_roi", FLIP_MIN_ROI_PCT)),
            float(s.value("flip_min_liq", FLIP_MIN_LIQUIDITY)),
            float(s.value("flip_min_vol", FLIP_MIN_VOLUME_DIVINE)),
        )

    def _save_flip_settings(self, *_):
        if not hasattr(self, "flip_min_profit_s"):
            return
        s = self.settings
        s.setValue("flip_min_profit", self.flip_min_profit_s.value())
        s.setValue("flip_min_roi", self.flip_min_roi_s.value())
        s.setValue("flip_min_liq", self.flip_min_liq_s.value())
        s.setValue("flip_min_vol", self.flip_min_vol_s.value())
        if hasattr(self, "flip_min"):
            self.flip_min.blockSignals(True)
            self.flip_min.setValue(self.flip_min_profit_s.value())
            self.flip_min.blockSignals(False)
        self.refresh_flips()

    # ------------------------------------------------------------------ flips
    def refresh_flips(self, *_):
        # 0.4.0: re-rank from live prices with the live Settings thresholds
        # (and price ages, so stale flips are demoted) instead of filtering
        # the worker's list by profit alone. The worker already did the
        # same with defaults; this keeps the tab honest after the user
        # changes a threshold without needing a fresh poe.ninja fetch.
        if not self.market:
            return
        # The Flips tab's quick Min-profit box is the same setting.
        if hasattr(self, "flip_min"):
            self.settings.setValue("flip_min_profit", self.flip_min.value())
        mn_profit, mn_roi, mn_liq, mn_vol = self._flip_thresholds()
        flips = find_flips(self.market.items, min_profit_ex=mn_profit, min_roi=mn_roi,
                           min_liquidity=mn_liq, min_volume_divine=mn_vol,
                           category_ages=self.market.category_ages)
        self.flips = flips
        rows = []
        for f in flips:
            first_input = f.inputs.split("× ", 1)[-1]
            it = self.by_name.get(first_input)
            rows.append({"kind": f.kind, "inputs": f.inputs, "output": f.output, "cost": f.cost_ex, "rev": f.revenue_ex,
                         "profit": f.profit_ex, "roi": f.roi_pct, "spread": f.spread_pct,
                         "per_hr": f.per_hour_ex, "gold": f.est_gold_fee, "liq": f.liquidity, "conf": f.confidence,
                         "_icon": it.image_url if it else "",
                         "_tip": f"{f.recipe} · Gold fee is an estimate, not deducted from profit"})
        self._set_flip_rows(rows)
        self.flip_empty.setText(
            "" if rows else
            f"No flips clear your thresholds (profit ≥ {mn_profit:g} Ex, spread ≥ {mn_roi:g}%, "
            f"liquidity ≥ {mn_liq:g}, volume ≥ {mn_vol:g} Divine/day). "
            "Lower a threshold in Settings to see more.")
        self._refresh_chains()

    def _set_flip_rows(self, rows: list[dict]) -> None:
        """Set flip rows, preserving scroll position (see RowModel.update_rows)."""
        bar = self.flip_view.verticalScrollBar()
        pos = bar.value() if bar is not None else 0
        if not self.flip_model.update_rows(rows, key="inputs"):
            self.flip_model.set_rows(rows)
        if bar is not None:
            bar.setValue(pos)

    # ------------------------------------------------------------- chains
    # The tester defaults to the user's loop: Chaos -> Exalted ->
    # Regal -> Chaos. Every currency in the exchange data is offered
    # in the tester combos, so any loop the user wants to test is
    # selectable — no currency is ever left out because it ranks low
    # on volume. The defaults are only the starting selection.
    DEFAULT_CHAIN_LOOP = ("Chaos Orb", "Exalted Orb", "Regal Orb")

    def _chain_currencies(self) -> list[MarketItem]:
        """Currencies for the chain tester combos: every currency in
        the exchange data, sorted by daily volume, so any loop is
        testable. No volume cutoff and no special-cased names — the
        live chain search bounds itself to liquid currencies, but the
        tester must let the user pick any currency at all."""
        if not self.market:
            return []
        curs = [it for it in self.market.items if it.category == "Currency"]
        curs.sort(key=lambda it: it.volume_divine, reverse=True)
        return curs

    def _fill_chain_combos(self) -> None:
        """Rebuild the tester combos from live prices, keeping the
        user's picks by item id (and the user's loop as the default:
        Chaos -> Exalted -> Regal -> Chaos)."""
        curs = self._chain_currencies()
        if not curs:
            return
        defaults = list(self.DEFAULT_CHAIN_LOOP)
        combos = [self.chain_start] + self.chain_hops
        for combo, default in zip(combos, defaults):
            current = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            for it in curs:
                combo.addItem(it.name, it.item_id)
            if current and any(it.item_id == current for it in curs):
                combo.setCurrentIndex(combo.findData(current))
            else:
                idx = combo.findText(default)
                if idx >= 0:
                    combo.setCurrentIndex(idx)
                else:
                    # _chain_currencies guarantees the defaults are in
                    # the list; if one is ever missing, say so in the
                    # log instead of silently leaving the first item.
                    log.warning("chain tester: default currency %r not in combo list", default)
            combo.blockSignals(False)
        # Hop 3 always returns to the start currency, so it is not a
        # choice: show the start currency and disable the combo. The
        # zip above only covers three combos, and without this the
        # third hop combo stayed empty after clear(), looking unset.
        hop3 = self.chain_hops[2]
        hop3.blockSignals(True)
        hop3.clear()
        for it in curs:
            hop3.addItem(it.name, it.item_id)
        idx = hop3.findData(self.chain_start.currentData())
        if idx >= 0:
            hop3.setCurrentIndex(idx)
        hop3.blockSignals(False)
        hop3.setEnabled(False)
        hop3.setToolTip("Hop 3 always returns to the start currency.")
        self._update_chain_labels()

    def _update_chain_labels(self, *_args) -> None:
        """Unit labels for the tester rates: "Exalted Orb per 1 Chaos
        Orb" — the rate is get-per-give, so the label has to name both
        sides or the number is meaningless."""
        if not hasattr(self, "chain_hops"):
            return
        sources = [self.chain_start.currentText(),
                   self.chain_hops[0].currentText(),
                   self.chain_hops[1].currentText()]
        targets = [self.chain_hops[0].currentText(),
                   self.chain_hops[1].currentText(),
                   self.chain_start.currentText()]
        for label, src, tgt in zip(self.chain_units, sources, targets):
            label.setText(f"{tgt} per 1 {src}" if src and tgt else "")
        # The disabled Hop 3 combo follows the start currency.
        hop3 = self.chain_hops[2]
        if hop3.currentData() != self.chain_start.currentData():
            hop3.blockSignals(True)
            idx = hop3.findData(self.chain_start.currentData())
            if idx >= 0:
                hop3.setCurrentIndex(idx)
            hop3.blockSignals(False)

    def _refresh_chains(self) -> None:
        """Live chain table + the verdict line, at poe.ninja
        mid-prices. Runs with the recipes refresh. The search
        evaluates every loop, but the table shows one best loop per
        start currency (see diversify_chains) — otherwise the top of
        the table is five identical 2-hop Chaos loops, because at
        mid-prices every loop's gross margin is ~0% and the ranking
        ties all the way down."""
        if not self.market or not hasattr(self, "chain_model"):
            return
        self._fill_chain_combos()
        chains = diversify_chains(find_chains(self.market.items, top_n=None))
        rows = []
        for c in chains:
            tip = f"{c.loop_text}\n{c.verdict}"
            if c.max_start_amount:
                tip += (f"\nBiggest size the volumes support: "
                        f"{c.max_start_amount:,.0f} {c.start_name}")
            if c.limiting_leg:
                tip += f" (limited by {c.limiting_leg})"
            rows.append({"loop": c.loop_text,
                         "inn": f"{c.start_amount:g} {c.start_name}",
                         "out": f"{c.end_amount:.2f} {c.start_name}",
                         "gross": c.gross_pct, "gold": c.est_gold_fee,
                         "max": c.max_start_amount or 0.0,
                         "verdict": "Pays" if c.profitable else "Loses",
                         "_tip": tip})
        if not self.chain_model.update_rows(rows, key="loop"):
            self.chain_model.set_rows(rows)
            # A fresh table sorts by column 0 descending in this Qt
            # build, which would show the smallest loop first and hide
            # the diversify order. Sort by Max (biggest size first)
            # when the model is rebuilt — the same order diversify
            # produces, and the loop the verdict line names. An
            # in-place refresh keeps whatever sort the user chose,
            # like the Advisor.
            self.chain_view.sortByColumn(5, Qt.DescendingOrder)
        if chains:
            best = chains[0]
            self.chain_verdict.setText(
                f"Best loop at live mid-prices: {best.loop_text} — {best.verdict}. "
                "Mid-price loops always close at zero; only beating the mid on a leg can make one pay.")
        else:
            self.chain_verdict.setText("No liquid currency loops to evaluate right now.")

    def _evaluate_chain_form(self) -> None:
        """Price the loop the user entered, at their rates."""
        if not self.market:
            return
        by_id = self.market.by_id
        start_id = self.chain_start.currentData()
        targets = [self.chain_hops[0].currentData(),
                   self.chain_hops[1].currentData(), start_id]
        rates = [r.value() for r in self.chain_rates]
        chain = evaluate_user_loop(by_id, start_id, targets, rates, self.chain_amount.value())
        if chain is None:
            self.chain_test_result.setText(
                "That is not a loop — pick three different currencies that return to the start, "
                "with a rate above 0 for each leg.")
            return
        limit = ""
        if chain.max_start_amount is not None:
            limit = (f" · biggest size the volumes support: {chain.max_start_amount:,.0f} "
                     f"{chain.start_name} (limited by {chain.limiting_leg})")
        self.chain_test_result.setText(
            f"{chain.loop_text}: {chain.start_amount:g} {chain.start_name} → "
            f"{chain.end_amount:.2f} {chain.start_name} ({chain.gross_pct:+.1f}%) · "
            f"~{chain.est_gold_fee:,} gold in fees{limit} — {chain.verdict}")

    # -------------------------------------------------------------- watchlist
    def _on_watch_kind_changed(self, kind: str) -> None:
        """Swap the threshold control between an Ex price and a % change."""
        if kind == "24h change %":
            self.watch_dir.clear()
            self.watch_dir.addItems(["rises by", "drops by"])
            self.watch_thr.setRange(1, 100)
            self.watch_thr.setDecimals(0)
            self.watch_thr.setSuffix(" %")
            self.watch_thr.setValue(10)
        else:
            self.watch_dir.clear()
            self.watch_dir.addItems(["rises above", "drops below"])
            self.watch_thr.setRange(0.01, 1_000_000)
            self.watch_thr.setDecimals(2)
            self.watch_thr.setSuffix(" Ex")
        self._prefill_watch_threshold(self.watch_item.currentText())

    def _prefill_watch_threshold(self, name: str) -> None:
        it = self.by_name.get(name)
        if not it:
            return
        if self.watch_kind.currentText() == "24h change %":
            self.watch_thr.setValue(10)
            return
        mult = 1.15 if self.watch_dir.currentIndex() == 0 else 0.85
        self.watch_thr.setValue(round(it.exalt_value * mult, 2))

    def _watch_add_clicked(self) -> None:
        it = self.by_name.get(self.watch_item.currentText().strip())
        if not it:
            self.statusBar().showMessage("Pick an item from the list first")
            return
        direction = "above" if self.watch_dir.currentIndex() == 0 else "below"
        if self.watch_kind.currentText() == "24h change %":
            added = self.db.add_watch(self.league, it.item_id, it.name, direction, 0.0,
                                      kind="change", pct=float(self.watch_thr.value()))
            self.refresh_watchlist()
            if added:
                self.statusBar().showMessage(
                    f"Alert added: {it.name} {direction} {self.watch_thr.value():g}% in 24h")
            else:
                self.statusBar().showMessage(f"Alert for {it.name} already existed — threshold updated instead")
            return
        added = self.db.add_watch(self.league, it.item_id, it.name, direction, self.watch_thr.value())
        self.refresh_watchlist()
        if added:
            self.statusBar().showMessage(f"Alert added: {it.name} {direction} {self.watch_thr.value():g} Ex")
        else:
            self.statusBar().showMessage(f"Alert for {it.name} already existed — threshold updated instead")

    def _watch_item(self, it: MarketItem | None) -> None:
        if not it:
            return
        self.tabs.setCurrentIndex(3)
        self.watch_item.setEditText(it.name)
        self._prefill_watch_threshold(it.name)
        self.watch_thr.setFocus()

    def refresh_watchlist(self) -> None:
        watches = self.db.get_watchlist(self.league)
        t = self.watch_table
        t.setUpdatesEnabled(False)
        t.setRowCount(0)
        t.setRowCount(len(watches))
        for r, w in enumerate(watches):
            it = self.by_id.get(w.item_id)
            ni = QTableWidgetItem(w.name)
            if it:
                icon = self.icons.get(it.image_url)
                if icon:
                    ni.setIcon(icon)
            t.setItem(r, 0, ni)
            if w.kind == "change":
                t.setItem(r, 1, QTableWidgetItem(
                    f"{'≥' if w.direction == 'above' else '≤'} {w.pct:g}% in 24h"))
                change = it.sparkline[-1] if it and it.sparkline else None
                now = QTableWidgetItem(f"{change:+.1f}%" if change is not None else "—")
            else:
                t.setItem(r, 1, QTableWidgetItem(f"{'≥' if w.direction == 'above' else '≤'} {w.threshold_ex:g} Ex"))
                now = QTableWidgetItem(fmt_ex(it.exalt_value) if it else "—")
            now.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            t.setItem(r, 2, now)
            if not w.enabled:
                status = "OFF"
            elif w.kind == "change" and it and it.sparkline and (
                    (w.direction == "above" and it.sparkline[-1] >= (w.pct or 0)) or
                    (w.direction == "below" and it.sparkline[-1] <= -(w.pct or 0))):
                status = "TRIGGERED"
            elif w.kind == "price" and it and ((w.direction == "above" and it.exalt_value >= w.threshold_ex) or
                         (w.direction == "below" and it.exalt_value <= w.threshold_ex)):
                status = "TRIGGERED"
            else:
                status = "WATCHING"
            st = QTableWidgetItem(status)
            st.setForeground(QColor(RED if status == "TRIGGERED" else (MUTED if status == "OFF" else GOLD)))
            t.setItem(r, 3, st)
            cb = QCheckBox()
            cb.setChecked(w.enabled)
            cb.toggled.connect(lambda on, wid=w.watch_id: (self.db.set_watch_enabled(wid, on), self.refresh_watchlist()))
            holder = QWidget()
            holder.setObjectName("Transparent")
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(8, 0, 0, 0)
            hl.addWidget(cb)
            t.setCellWidget(r, 4, holder)
            rm = QPushButton("×")
            rm.setAccessibleName("Remove item")
            rm.setObjectName("Danger")
            rm.setFixedWidth(34)
            rm.setStyleSheet("padding: 0px; min-height: 0px;")
            rm.setToolTip("Remove from watchlist")
            rm.clicked.connect(lambda _=False, wid=w.watch_id: (self.db.delete_watch(wid), self.refresh_watchlist()))
            t.setCellWidget(r, 5, rm)
        t.setUpdatesEnabled(True)
        fit_column_widths(t)

    # ------------------------------------------------------------ price check
    def _on_pc_toggled(self, on: bool) -> None:
        if hasattr(self, "clip"):
            self.clip.set_enabled(on)
        self.settings.setValue("clipboard_on", on)

    def _pc_check_pasted(self) -> None:
        """Value item text pasted by hand — same check as the Ctrl+C watcher.

        Nothing is read until this button is pressed: the app never polls
        the clipboard in the background.
        """
        text = self.pc_paste.toPlainText()
        parsed = parse_item_text(text)
        if parsed is None:
            self.pc_name.setText("Nothing checked yet")
            self.pc_price.setText("")
            self.pc_details.setText(
                f"<span style='color:{MUTED}'>That text does not look like a PoE item. "
                f"Copy an item in-game with Ctrl+C and paste the text here.</span>")
            self.pc_add.setEnabled(False)
            self.pc_watch.setEnabled(False)
            return
        self._show_price_check(parsed)

    def on_item_copied(self, parsed: ParsedItem) -> None:
        self._show_price_check(parsed)

    def _show_price_check(self, parsed: ParsedItem) -> None:
        self.last_parsed = parsed
        if not self.market:
            self.pc_name.setText(parsed.lookup_names[0])
            self.pc_price.setText("Prices loading…")
            return
        # 0.5.3: check_price() is the honest verdict — exact match, close
        # match only (the price may be for a different item), or no
        # exchange price at all (gear, maps, Waystones). 0.9.0: a Unique
        # with no exchange price also gets its poe2scout cross-check
        # price when one is known — shown as a cross-check, never as
        # an exchange price, and never added to the stash value.
        res = check_price(parsed, self.market.items, self.scout_prices)
        it = res.item
        self.last_parsed_item = it
        qty = parsed.stack_size
        if not it:
            self.pc_name.setText(parsed.lookup_names[0])
            if res.scout_price_ex is not None:
                self.pc_price.setText(f"{fmt_ex(res.scout_price_ex)} Ex (poe2scout)")
            else:
                self.pc_price.setText("No exchange price")
            self.pc_icon.clear()
            self.pc_icon.hide()
            self.pc_details.setText(
                f"<span style='color:{MUTED}'>Rarity: {parsed.rarity or '?'} · {parsed.item_class or ''}<br>"
                f"{res.confidence_note}</span>")
            self.pc_add.setEnabled(False)
            self.pc_watch.setEnabled(False)
            self.notify("Price check", f"{parsed.lookup_names[0]}: no exchange price")
            return
        total = it.exalt_value * qty
        icon = self.icons.get(it.image_url)
        self.pc_icon.setPixmap(icon.pixmap(64, 64) if icon else self.windowIcon().pixmap(64, 64))
        self.pc_icon.show()
        self.pc_name.setText(it.name + (f"  ×{qty}" if qty > 1 else ""))
        self.pc_price.setText(f"{fmt_ex(total)} Ex" if qty > 1 else f"{fmt_ex(it.exalt_value)} Ex")
        max_log_vol = max((math.log1p(max(0.0, i.volume_divine)) for i in self.market.items), default=1.0)
        liq = liquidity_score(it, max_log_vol)
        fc = self.forecaster.forecast_pct(it.item_id)
        # 0.5.3: say how sure the match is, and show the item's own
        # modifiers as written — a fuzzy match must not look exact, and
        # modifiers are shown, never valued per-modifier (the exchange
        # data has no prices for individual modifiers).
        details = (
            f"Each: <b>{fmt_ex(it.exalt_value)} Ex</b> · {fmt_ex(it.chaos_value)} Chaos<br>"
            f"7 days: <span style='color:{GREEN if display_change_7d(it.name, it.total_change_7d) >= 0 else RED}'>{display_change_7d(it.name, it.total_change_7d):+.1f}%</span> · "
            f"Liquidity {liq:.0f}/100 · Forecast {fc:+.1f}%"
            + ("" if self.forecaster.report.useful else " (info only)")
            + f"<br><span style='color:{MUTED}'>{res.confidence_note}</span>")
        if res.modifiers:
            details += "<br><span style='color:" + MUTED + "'>On the item: " + " · ".join(res.modifiers) + "</span>"
        self.pc_details.setText(details)
        self.pc_add.setEnabled(True)
        self.pc_add.setText(f"Add {qty} to stash")
        self.pc_watch.setEnabled(True)
        self.pc_hist_rows.insert(0, {"time": datetime.datetime.now().strftime("%H:%M:%S"), "name": it.name, "qty": qty,
                                     "each": it.exalt_value, "total": total, "_icon": it.image_url})
        self.pc_hist_rows = self.pc_hist_rows[:100]
        self.pc_hist_model.set_rows(list(self.pc_hist_rows))
        auto_note = ""
        if self.pc_autoadd.isChecked():
            # Auto-add only on an exact name match. The fuzzy fallback in
            # match_market_item can mis-match a similarly-named item, and
            # silently adding the wrong item to the stash is worse than not
            # auto-adding (REVIEW M11).
            exact = it.name.lower() in [n.lower() for n in parsed.lookup_names]
            if exact:
                self.db.add_to_stash(self.league, it.item_id, it.name, qty)
                self.refresh_stash()
                auto_note = " · Added to stash"
                self.statusBar().showMessage(f"Auto-added {qty}× {it.name} to your stash")
            else:
                auto_note = " · Not auto-added (fuzzy match — add it yourself if this is the right item)"
        self.notify(f"{it.name}" + (f" ×{qty}" if qty > 1 else ""),
                    f"{fmt_ex(total)} Ex  ({fmt_ex(it.exalt_value)} each · {display_change_7d(it.name, it.total_change_7d):+.0f}% 7d){auto_note}")

    def _pc_add_to_stash(self) -> None:
        if self.last_parsed_item and self.last_parsed:
            it = self.last_parsed_item
            self.db.add_to_stash(self.league, it.item_id, it.name, self.last_parsed.stack_size)
            self.refresh_stash()
            self.statusBar().showMessage(f"Added {self.last_parsed.stack_size}× {it.name} to your stash")

    # -------------------------------------------------------------- collector
    def _install_menu(self) -> None:
        desktop_integration.save_icon(app_icon().pixmap(64, 64))
        msg = desktop_integration.install_menu()
        if desktop_integration.is_supported():
            self.menu_btn.setText("In application menu")
        self.statusBar().showMessage(msg)

    def _install_collector(self) -> None:
        # Packaged build: the systemd unit collector.install() writes
        # points at <APP_DIR>/scripts/collector.py run by the venv
        # Python, neither of which exists in the frozen bundle — the
        # timer would fail every hour. Refuse, instead of installing
        # a broken timer. Source installs are unaffected.
        if getattr(sys, "frozen", False):
            QMessageBox.information(
                self, "Background collector",
                "The packaged release cannot install the hourly collector: "
                "it needs the source install (./run.sh). "
                "The app still fetches prices and records snapshots while it runs.")
            return
        msg = collector.install(self.league)
        self.col_status.setText("Status: " + collector.status())
        if collector.systemd_available():
            msg += ("\n\nRemove it any time from this tab or with:\n"
                    "systemctl --user disable --now poe2-market-collector.timer")
        QMessageBox.information(self, "Background collector", msg)

    def _remove_collector(self) -> None:
        msg = collector.uninstall()
        self.col_status.setText("Status: " + collector.status())
        self.statusBar().showMessage(msg)

    # ------------------------------------------------------------ backfill
    def _start_backfill(self) -> None:
        """Manual league-launch history backfill (0.5.0). Never automatic."""
        if self._backfill_worker and self._backfill_worker.isRunning():
            return
        if not self.market:
            self.backfill_status.setText("Load prices first — the backfill needs the current item list.")
            return
        from poe2_market_ml.data.backfill import BACKFILL_LIMIT, details_id_map
        self._backfill_seq += 1
        self.backfill_btn.setEnabled(False)
        self.backfill_status.setText(
            f"Backfilling top {BACKFILL_LIMIT} items by volume from league launch…")
        self._backfill_worker = BackfillWorker(
            self.league, list(self.market.items), details_id_map(self.db, self.league),
            seq=self._backfill_seq)
        self._backfill_worker.done.connect(self._on_backfill_done)
        self._backfill_worker.failed.connect(self._on_backfill_failed)
        self._backfill_worker.start()
        log.info("backfill #%d started from Settings", self._backfill_seq)

    def _on_backfill_done(self, result) -> None:
        self.backfill_btn.setEnabled(True)
        self.backfill_status.setText(result.summary())
        log.info("backfill done: %s", result.summary())
        if result.failed:
            log.info("backfill failures: %s", "; ".join(f"{n} ({r})" for n, r in result.failed[:10]))
        # New history changes what the model can train on — retrain on
        # the loaded items so forecasts pick up the backfilled days.
        if self.market and result.stored:
            self._start_ml_training(list(self.market.items), self.league)

    def _on_backfill_failed(self, msg: str) -> None:
        self.backfill_btn.setEnabled(True)
        self.backfill_status.setText("Backfill failed — prices are unaffected. See the log for details.")
        log.warning("backfill failed: %s", msg)

    # ------------------------------------------------------------ snapshot sync
    def _refresh_sync_status(self) -> None:
        """Settings line showing the last successful snapshot merge."""
        last = self.db.get_last_snapshot_sync()
        if last:
            when = datetime.datetime.fromtimestamp(last).strftime("%Y-%m-%d %H:%M")
            self.sync_status.setText(f"Last snapshot sync: {when}")
        else:
            self.sync_status.setText("Last snapshot sync: never")

    def _start_snapshot_sync(self) -> None:
        """Manual snapshot merge (0.5.1), on its own thread."""
        if self._sync_worker and self._sync_worker.isRunning():
            return
        self._sync_seq += 1
        self.sync_btn.setEnabled(False)
        self.sync_status.setText("Syncing snapshots from GitHub Actions…")
        self._sync_worker = SnapshotSyncWorker(force=True, seq=self._sync_seq)
        self._sync_worker.done.connect(self._on_snapshot_sync_done)
        self._sync_worker.failed.connect(self._on_snapshot_sync_failed)
        self._sync_worker.start()
        log.info("snapshot sync #%d started from Settings", self._sync_seq)

    def _on_snapshot_sync_done(self, result) -> None:
        self.sync_btn.setEnabled(True)
        if result is None:
            self.sync_status.setText("Snapshot sync: nothing to merge (no snapshots branch yet).")
            log.info("snapshot sync done: nothing to merge")
        elif result.skipped:
            # A real reason (download failed, already synced today),
            # not the old "no snapshots branch yet" when the branch exists.
            self.sync_status.setText(f"Snapshot sync: {result.skipped}.")
            self.statusBar().showMessage(f"Snapshot sync: {result.skipped}.")
            log.info("snapshot sync done: skipped: %s", result.skipped)
        else:
            self._refresh_sync_status()
            self.statusBar().showMessage(result.summary())
            log.info("snapshot sync done: %s", result.summary())
        if self.market:
            # New history changes what the model can train on.
            self._start_ml_training(list(self.market.items), self.league)

    def _on_snapshot_sync_failed(self, msg: str) -> None:
        self.sync_btn.setEnabled(True)
        self._refresh_sync_status()
        self.statusBar().showMessage("Snapshot sync failed — your data is unchanged.")
        log.warning("snapshot sync failed: %s", msg)


def main() -> None:
    ensure_bundled_ca_bundle()
    app = QApplication(sys.argv)
    app.setApplicationName("PoE 2 Market Advisor")
    app.setDesktopFileName("poe2-market-advisor")
    app.setQuitOnLastWindowClosed(False)
    load_fonts()
    app.setStyleSheet(THEME)
    # 0.5.1: merge the GitHub Actions snapshots branch into the local
    # DB before the window loads data — at most once a day, and when
    # another instance is running. Since 0.7.6 it also works in the
    # packaged build (no git checkout there): the branch database is
    # downloaded over HTTPS. Any failure is logged and the app starts
    # with the local DB; the merge never replaces the local file.
    try:
        _sync = maybe_auto_sync()
        if _sync is not None:
            log.info("startup snapshot sync: %s", _sync.summary())
    except Exception:
        log.exception("startup snapshot sync failed, continuing with local data")
    win = MainWindow()
    desktop_integration.save_icon(app_icon().pixmap(64, 64))
    if not ("--tray" in sys.argv and QSystemTrayIcon.isSystemTrayAvailable()):
        win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
