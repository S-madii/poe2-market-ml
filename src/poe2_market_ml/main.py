"""PoE 2 Market & Farm Advisor - desktop app."""
from __future__ import annotations

import datetime
import math
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass

from PySide6.QtCore import QSettings, QStringListModel, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDoubleSpinBox,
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
    QPushButton,
    QSpinBox,
    QSplitter,
    QSystemTrayIcon,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from poe2_market_ml.domain.act_mapper import ACTS
from poe2_market_ml.domain.buy_advisor import BuyOpportunity, find_buy_opportunities, summarize_shopping_list
from poe2_market_ml.platform.clipboard_watch import ClipboardWatcher, ParsedItem, match_market_item
from poe2_market_ml.data.fetcher import DEFAULT_LEAGUE, EXCHANGE_CATEGORIES, MarketData, MarketItem, PoeNinjaFetcher
from poe2_market_ml.data.icons import IconCache
from poe2_market_ml.domain.ml_engine import PriceForecaster, Recommendation, goal_in_exalts, liquidity_score, rank_for_stage
from poe2_market_ml.domain.planner import Flip, check_watchlist, find_flips, plan_sales
from poe2_market_ml.data.storage import APP_DIR, CACHE_TTL_SECONDS, MarketDatabase
from poe2_market_ml.platform import desktop_integration
from poe2_market_ml.ui.widgets import (
    GOLD,
    GREEN,
    MUTED,
    OBJ_ROLE,
    RED,
    THEME,
    BadgeDelegate,
    Col,
    KpiCard,
    PriceChart,
    RowModel,
    SortProxy,
    SparklineDelegate,
    app_icon,
    fmt_ex,
    fmt_pct,
    liq_color,
    pct_color,
    set_empty_hint,
)


import sys as _sys
_sys.path.insert(0, str(APP_DIR / "scripts"))
import collector
@dataclass
class LoadResult:
    market: MarketData
    forecaster: PriceForecaster
    flips: list[Flip]
    stats: dict
    last_fetch: int | None
    cache_only: bool = False


class DataWorker(QThread):
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, league: str, force: bool, cache_only: bool = False) -> None:
        super().__init__()
        self.league, self.force, self.cache_only = league, force, cache_only

    def run(self) -> None:
        try:
            db = MarketDatabase()
            market = PoeNinjaFetcher(db).fetch_all(self.league, force_refresh=self.force, cache_only=self.cache_only)
            if not market.items:
                self.failed.emit("No data returned - check league name / internet. " + "; ".join(market.errors[:3]))
                return
            fc = PriceForecaster()
            fc.train(market.items, db.get_daily_closes(self.league))
            self.done.emit(LoadResult(market, fc, find_flips(market.items), db.snapshot_stats(self.league),
                                      db.get_last_fetch_time(self.league), self.cache_only))
        except Exception as exc:  # keep the UI alive no matter what
            self.failed.emit(f"{type(exc).__name__}: {exc}")


# ===================================================================== helpers
def card(parent_layout=None, margins=(14, 12, 14, 12)) -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("Card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(*margins)
    lay.setSpacing(8)
    if parent_layout is not None:
        parent_layout.addWidget(f)
    return f, lay


def section(text: str) -> QLabel:
    lbl = QLabel(text)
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
              sortable: bool = True) -> tuple[QTableView, SortProxy]:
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
    v.verticalHeader().setDefaultSectionSize(34)
    v.setShowGrid(False)
    v.setWordWrap(False)
    v.setIconSize(v.iconSize().__class__(24, 24))
    hdr = v.horizontalHeader()
    hdr.setSectionResizeMode(QHeaderView.ResizeToContents)
    hdr.setHighlightSections(False)
    if stretch_col is not None:
        hdr.setSectionResizeMode(stretch_col, QHeaderView.Stretch)
    for c in spark_cols:
        v.setItemDelegateForColumn(c, SparklineDelegate(v))
        hdr.setSectionResizeMode(c, QHeaderView.Fixed)
        v.setColumnWidth(c, 78)
    for c in badge_cols:
        v.setItemDelegateForColumn(c, BadgeDelegate(v))
        hdr.setSectionResizeMode(c, QHeaderView.Fixed)
        v.setColumnWidth(c, 98)
    return v, proxy


def notify_send(title: str, msg: str) -> None:
    if shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "-a", "PoE 2 Market", title, msg])


# ================================================================= main window
class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("PoE 2 Market & Farm Advisor")
        self.setWindowIcon(app_icon())
        self.resize(1380, 860)

        self.settings = QSettings("poe2-market-ml", "advisor")
        self.db = MarketDatabase()
        self.icons = IconCache(self)
        self.market: MarketData | None = None
        self.by_id: dict[str, MarketItem] = {}
        self.by_name: dict[str, MarketItem] = {}
        self.forecaster = PriceForecaster()
        self.flips: list[Flip] = []
        self.recs: list[Recommendation] = []
        self.worker: DataWorker | None = None
        self.selected_item: MarketItem | None = None
        self.last_parsed: ParsedItem | None = None
        self.last_parsed_item: MarketItem | None = None
        self._really_quit = False
        self._stash_loading = False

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
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_search)
        self.load_market(force=False, cache_only=True)  # show cached prices instantly, then refresh
    @property
    def league(self) -> str:
        return self.league_edit.text().strip() or DEFAULT_LEAGUE

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        main = QVBoxLayout(root)
        main.setContentsMargins(14, 12, 14, 8)
        main.setSpacing(10)

        # header bar ------------------------------------------------------
        header = QFrame()
        header.setObjectName("HeaderBar")
        h = QHBoxLayout(header)
        h.setContentsMargins(16, 10, 16, 10)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        t = QLabel("PoE 2 Market & Farm Advisor")
        t.setObjectName("Title")
        titles.addWidget(t)
        self.subtitle = subtle("poe.ninja live exchange · ML price forecasts", wrap=False)
        titles.addWidget(self.subtitle)
        h.addLayout(titles)
        h.addStretch()

        self.act_combo = QComboBox()
        self.act_combo.addItems(list(ACTS))
        self.level_spin = QSpinBox()
        self.level_spin.setRange(1, 100)
        self.goal_spin = QDoubleSpinBox()
        self.goal_spin.setRange(1, 100000)
        self.goal_spin.setDecimals(0)
        self.goal_curr = QComboBox()
        self.goal_curr.addItems(["Exalted Orb", "Chaos Orb", "Divine Orb"])
        for label, w in (("Stage", self.act_combo), ("Level", self.level_spin), ("Goal", self.goal_spin), ("", self.goal_curr)):
            if label:
                h.addWidget(subtle(label, wrap=False))
            h.addWidget(w)
        self.refresh_btn = QPushButton("⟳  Refresh")
        self.refresh_btn.setToolTip("Fetch fresh prices from poe.ninja (F5)")
        self.refresh_btn.clicked.connect(lambda: self.load_market(force=True))
        h.addSpacing(8)
        h.addWidget(self.refresh_btn)
        main.addWidget(header)

        # KPI row ---------------------------------------------------------
        kpis = QHBoxLayout()
        kpis.setSpacing(10)
        self.k_div = KpiCard("1 Divine Orb")
        self.k_chaos = KpiCard("1 Chaos Orb")
        self.k_goal = KpiCard("Your goal")
        self.k_model = KpiCard("ML forecast")
        self.k_hist = KpiCard("Price history")
        self.k_sync = KpiCard("Last sync")
        for k in (self.k_div, self.k_chaos, self.k_goal, self.k_model, self.k_hist, self.k_sync):
            kpis.addWidget(k)
        main.addLayout(kpis)

        # tabs ------------------------------------------------------------
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_advisor_tab(), "📈  Advisor")
        self.tabs.addTab(self._build_stash_tab(), "🎒  My Stash && Sell Plan")
        self.tabs.addTab(self._build_flips_tab(), "🔁  Flip Finder")
        self.tabs.addTab(self._build_watch_tab(), "🔔  Watchlist")
        self.tabs.addTab(self._build_buy_tab(), "🛒  Buy && Plan")
        self.tabs.addTab(self._build_pricecheck_tab(), "📋  Price Check")
        self.tabs.addTab(self._build_settings_tab(), "⚙  Settings")
        main.addWidget(self.tabs, stretch=1)

        self.statusBar().showMessage("Starting…")

        for sig in (self.act_combo.currentTextChanged, self.goal_curr.currentTextChanged):
            sig.connect(self._on_context_changed)
        for sig in (self.level_spin.valueChanged, self.goal_spin.valueChanged):
            sig.connect(self._on_context_changed)

    # ---------------------------------------------------------------- advisor
    def _build_advisor_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)

        bar = QHBoxLayout()
        self.adv_cat = QComboBox()
        self.adv_cat.addItems(["All"] + EXCHANGE_CATEGORIES)
        self.adv_search = QLineEdit()
        self.adv_search.setPlaceholderText("🔍  Search items…  (Ctrl+F)")
        self.adv_search.setClearButtonEnabled(True)
        self.adv_liquid = QCheckBox("Hide illiquid")
        self.adv_liquid.setChecked(True)
        bar.addWidget(subtle("Category", wrap=False))
        bar.addWidget(self.adv_cat)
        bar.addWidget(self.adv_search, stretch=1)
        bar.addWidget(self.adv_liquid)
        lay.addLayout(bar)
        self.adv_hint = subtle("")
        lay.addWidget(self.adv_hint)

        self.adv_model = RowModel([
            Col("rank", "#", "num"),
            Col("name", "Item", "name"),
            Col("category", "Cat"),
            Col("action", "Signal", "badge", tooltip="SELL NOW / HOLD only appear when the ML model beats the baseline"),
            Col("ex", "Ex", "num", fmt_ex),
            Col("chaos", "Ch", "num", fmt_ex),
            Col("spark", "7d", "spark"),
            Col("chg", "7d %", "num", fmt_pct, pct_color),
            Col("fc", "24h", "num", fmt_pct, pct_color, tooltip="Model forecast of next-day price change"),
            Col("liq", "Liq", "num", lambda v: f"{v:.0f}", liq_color, tooltip="0-100, based on 24h trade volume"),
            Col("units", "Goal", "num", lambda v: f"{v:.1f}×" if v < 1e6 else "—",
                tooltip="How many you need to sell to reach your goal"),
        ], self.icons)
        self.adv_view, self.adv_proxy = make_view(self.adv_model, spark_cols=(6,), badge_cols=(3,))
        set_empty_hint(self.adv_view, "Loading prices from poe.ninja…")
        self.adv_view.selectionModel().selectionChanged.connect(self._on_adv_selected)
        self.adv_view.doubleClicked.connect(lambda _: self._add_selected_to_stash())

        # detail panel
        detail, d = card(margins=(16, 14, 16, 14))
        detail.setMinimumWidth(360)
        top = QHBoxLayout()
        self.det_icon = QLabel()
        self.det_icon.setFixedSize(52, 52)
        self.det_name = QLabel("Select an item")
        self.det_name.setObjectName("Section")
        self.det_name.setWordWrap(True)
        top.addWidget(self.det_icon)
        top.addWidget(self.det_name, stretch=1)
        d.addLayout(top)
        self.det_price = QLabel("")
        self.det_price.setObjectName("Big")
        d.addWidget(self.det_price)
        self.det_grid = QGridLayout()
        self.det_grid.setHorizontalSpacing(14)
        self.det_fields: dict[str, QLabel] = {}
        for i, key in enumerate(["Chaos", "Signal", "24h volume", "Liquidity", "Forecast 24h", "7 days", "Sell for goal", "Where to get"]):
            k = subtle(key, wrap=False)
            v = QLabel("—")
            v.setWordWrap(True)
            v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.det_grid.addWidget(k, i, 0, Qt.AlignTop)
            self.det_grid.addWidget(v, i, 1)
            self.det_fields[key] = v
        d.addLayout(self.det_grid)
        self.det_chart = PriceChart()
        d.addWidget(self.det_chart, stretch=1)
        btns = QHBoxLayout()
        b_add = QPushButton("＋ Stash")
        b_add.clicked.connect(self._add_selected_to_stash)
        b_watch = ghost("🔔 Watch")
        b_watch.clicked.connect(lambda: self._watch_item(self.selected_item))
        b_copy = ghost("Copy")
        b_copy.clicked.connect(lambda: self.selected_item and QGuiApplication.clipboard().setText(self.selected_item.name))
        for b in (b_add, b_watch, b_copy):
            btns.addWidget(b)
        d.addLayout(btns)

        split = QSplitter(Qt.Horizontal)
        split.addWidget(self.adv_view)
        split.addWidget(detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        split.setSizes([1030, 380])
        lay.addWidget(split, stretch=1)

        self.adv_cat.currentTextChanged.connect(self.refresh_advisor)
        self.adv_search.textChanged.connect(self.refresh_advisor)
        self.adv_liquid.toggled.connect(self.refresh_advisor)
        return w

    # ------------------------------------------------------------------ stash
    def _build_stash_tab(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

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
        add = QHBoxLayout()
        self.stash_item = QComboBox()
        self.stash_item.setEditable(True)
        self.stash_item.setInsertPolicy(QComboBox.NoInsert)
        self.stash_item.lineEdit().setPlaceholderText("Start typing an item name…")
        self.stash_qty = QSpinBox()
        self.stash_qty.setRange(1, 100000)
        b = QPushButton("＋ Add")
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
        sh.setSectionResizeMode(QHeaderView.ResizeToContents)
        sh.setSectionResizeMode(0, QHeaderView.Stretch)
        sh.setSectionResizeMode(6, QHeaderView.Fixed)  # room for the ✕ button
        self.stash_table.setColumnWidth(6, 46)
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
        self.plan_view, _ = make_view(self.plan_model, stretch_col=4, sortable=False)
        set_empty_hint(self.plan_view, "Add sellable items to your stash to get a sell plan.")
        r.addWidget(self.plan_view, stretch=1)
        self.plan_result = QLabel("")
        self.plan_result.setWordWrap(True)
        self.plan_result.setTextFormat(Qt.RichText)
        r.addWidget(self.plan_result)
        lay.addWidget(right, stretch=2)
        return w

    # ------------------------------------------------------------------ flips
    def _build_flips_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        bar = QHBoxLayout()
        bar.addWidget(subtle(
            "Profitable conversions found in current prices. Shards: 10 auto-combine into an orb. "
            "Runes: 3 → next tier at the Reforging Bench. Essences / Soul Cores are gambles (median outcome). "
            "Currency Exchange Gold fees are NOT included."), stretch=1)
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
            Col("gold", "~Gold", "num", lambda v: f"{v:,}", tooltip="Estimated Currency Exchange Gold fee (not from API)"),
            Col("liq", "Liquidity", "num", lambda v: f"{v:.0f}", liq_color),
            Col("conf", "Confidence", "badge"),
        ], self.icons)
        self.flip_view, _ = make_view(self.flip_model, badge_cols=(9,), stretch_col=2)
        self.flip_view.setColumnWidth(9, 190)
        set_empty_hint(self.flip_view, "No profitable conversions right now.")
        lay.addWidget(self.flip_view, stretch=1)
        self.flip_empty = subtle("")
        lay.addWidget(self.flip_empty)
        return w

    # -------------------------------------------------------------- watchlist
    def _build_watch_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        c, cl = card()
        cl.addWidget(section("Price alerts"))
        cl.addWidget(subtle("You get a desktop notification when a price crosses your threshold "
                            "(checked on every refresh, and hourly by the background collector if installed). "
                            "Each alert fires at most once every 6 hours."))
        row = QHBoxLayout()
        self.watch_item = QComboBox()
        self.watch_item.setEditable(True)
        self.watch_item.setInsertPolicy(QComboBox.NoInsert)
        self.watch_item.lineEdit().setPlaceholderText("Item…")
        self.watch_dir = QComboBox()
        self.watch_dir.addItems(["rises above", "drops below"])
        self.watch_thr = QDoubleSpinBox()
        self.watch_thr.setRange(0.01, 1_000_000)
        self.watch_thr.setDecimals(2)
        self.watch_thr.setSuffix(" Ex")
        self.watch_item.currentTextChanged.connect(self._prefill_watch_threshold)
        b = QPushButton("＋ Add alert")
        b.clicked.connect(self._watch_add_clicked)
        row.addWidget(self.watch_item, stretch=1)
        row.addWidget(self.watch_dir)
        row.addWidget(self.watch_thr)
        row.addWidget(b)
        cl.addLayout(row)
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
        wh.setSectionResizeMode(QHeaderView.ResizeToContents)
        wh.setSectionResizeMode(0, QHeaderView.Stretch)
        wh.setSectionResizeMode(5, QHeaderView.Fixed)  # room for the ✕ button
        self.watch_table.setColumnWidth(5, 46)
        set_empty_hint(self.watch_table, "No price alerts yet.\nPick an item above and set a threshold.")
        lay.addWidget(self.watch_table, stretch=1)
        return w

    # ------------------------------------------------------------ buy & plan
    def _build_buy_tab(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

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
        self.buy_view, self.buy_proxy = make_view(self.buy_model, badge_cols=(1,), stretch_col=0)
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
        b_add = QPushButton("＋ Add")
        b_add.clicked.connect(self._shop_add_clicked)
        add.addWidget(self.shop_item, stretch=1)
        add.addWidget(self.shop_qty)
        add.addWidget(b_add)
        r.addLayout(add)

        self.shop_table = QTableWidget(0, 6)
        self.shop_table.setHorizontalHeaderLabels(["Item", "Qty", "Total (Ex)", "vs 7d", "Verdict", ""])
        self.shop_table.verticalHeader().setVisible(False)
        self.shop_table.verticalHeader().setDefaultSectionSize(34)
        self.shop_table.setShowGrid(False)
        self.shop_table.setAlternatingRowColors(True)
        self.shop_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.shop_table.setSelectionMode(QAbstractItemView.NoSelection)
        sh = self.shop_table.horizontalHeader()
        sh.setSectionResizeMode(QHeaderView.ResizeToContents)
        sh.setSectionResizeMode(0, QHeaderView.Stretch)
        sh.setSectionResizeMode(5, QHeaderView.Fixed)  # room for the ✕ button
        self.shop_table.setColumnWidth(5, 46)
        set_empty_hint(self.shop_table, "Your shopping list is empty.\nDouble-click a dip on the left to add it.")
        sh.setSectionResizeMode(1, QHeaderView.Fixed)
        self.shop_table.setColumnWidth(1, 76)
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
        self.buy_model.set_rows(rows)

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
            rm = QPushButton("✕")
            rm.setObjectName("Danger")
            rm.setFixedWidth(32)
            rm.clicked.connect(lambda _=False, iid=e.item_id: (self.db.delete_shopping(self.league, iid), self.refresh_shopping()))
            t.setCellWidget(r, 5, rm)
        t.setUpdatesEnabled(True)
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
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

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
        self.pc_add = QPushButton("＋ Add to stash")
        self.pc_add.setEnabled(False)
        self.pc_add.clicked.connect(self._pc_add_to_stash)
        self.pc_watch = ghost("🔔 Watch")
        self.pc_watch.setEnabled(False)
        self.pc_watch.clicked.connect(lambda: self._watch_item(self.last_parsed_item))
        pb.addWidget(self.pc_add)
        pb.addWidget(self.pc_watch)
        pb.addStretch()
        l.addLayout(pb)
        l.addStretch()
        lay.addWidget(left, stretch=2)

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
        v, _ = make_view(self.pc_hist_model, sortable=False)
        set_empty_hint(v, "Items you Ctrl+C in-game show up here.")
        r.addWidget(v, stretch=1)
        lay.addWidget(right, stretch=3)
        return w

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
        self.league_edit = QLineEdit(DEFAULT_LEAGUE)
        apply_btn = ghost("Apply")
        apply_btn.clicked.connect(lambda: (self.settings.setValue("league", self.league), self.load_market(force=False)))
        lrow.addWidget(self.league_edit, stretch=1)
        lrow.addWidget(apply_btn)
        form.addRow("League", lrow)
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
        l.addLayout(form)

        l.addSpacing(10)
        l.addWidget(section("Background collector"))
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
        l.addSpacing(10)
        l.addWidget(subtle(f"Data folder: {APP_DIR}"))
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
        return w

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
        self.league_edit.setText(s.value("league", DEFAULT_LEAGUE))
        self.act_combo.setCurrentText(s.value("act", "Act 4 (Lv 46–54)"))
        self.level_spin.setValue(int(s.value("level", 53)))
        self.goal_spin.setValue(float(s.value("goal", 50)))
        self.goal_curr.setCurrentText(s.value("goal_curr", "Exalted Orb"))
        self.adv_cat.setCurrentText(s.value("category", "All"))
        self.refresh_min.setValue(int(s.value("refresh_min", 30)))
        self.tray_close.setChecked(s.value("tray_close", True, type=bool))
        self.notif_on.setChecked(s.value("notif_on", True, type=bool))
        geo = s.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        self.col_status.setText("Status: " + collector.status())

    def _save_settings(self) -> None:
        s = self.settings
        s.setValue("league", self.league)
        s.setValue("act", self.act_combo.currentText())
        s.setValue("level", self.level_spin.value())
        s.setValue("goal", self.goal_spin.value())
        s.setValue("goal_curr", self.goal_curr.currentText())
        s.setValue("category", self.adv_cat.currentText())
        s.setValue("refresh_min", self.refresh_min.value())
        s.setValue("tray_close", self.tray_close.isChecked())
        s.setValue("notif_on", self.notif_on.isChecked())
        s.setValue("clipboard_on", self.pc_toggle.isChecked())
        s.setValue("geometry", self.saveGeometry())

    def _apply_refresh_interval(self) -> None:
        if not hasattr(self, "refresh_timer"):
            return
        m = self.refresh_min.value()
        if m == 0:
            self.refresh_timer.stop()
        else:
            self.refresh_timer.start(max(20, m) * 60_000)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._save_settings()
        if not self._really_quit and self.tray_close.isChecked() and self.tray.isVisible():
            self.hide()
            event.ignore()
            if not self.settings.value("tray_hint_shown", False, type=bool):
                self.notify("Still running", "PoE 2 Market Advisor keeps running in the tray. Right-click the icon to quit.")
                self.settings.setValue("tray_hint_shown", True)
            return
        if self.worker and self.worker.isRunning():
            self.worker.wait(3000)
        self.tray.hide()
        event.accept()
        QApplication.quit()

    # ------------------------------------------------------------ data loading
    def load_market(self, force: bool, cache_only: bool = False) -> None:
        if self.worker and self.worker.isRunning():
            return
        self.refresh_btn.setEnabled(False)
        self.refresh_btn.setText("⟳  Loading…")
        self.statusBar().showMessage("Loading cached prices…" if cache_only else
                                     "Fetching poe.ninja exchange data and training model…")
        self.worker = DataWorker(self.league, force, cache_only)
        self.worker.done.connect(self._on_loaded)
        self.worker.failed.connect(self._on_failed)
        self.worker.start()

    def _on_failed(self, msg: str) -> None:
        self.refresh_btn.setEnabled(True)
        self.refresh_btn.setText("⟳  Refresh")
        self.statusBar().showMessage("Error: " + msg)

    def _on_loaded(self, res: LoadResult) -> None:
        self.refresh_btn.setEnabled(True)
        self.refresh_btn.setText("⟳  Refresh")
        self.market = res.market
        self.by_id = res.market.by_id
        self.by_name = {it.name: it for it in res.market.items}
        self.forecaster = res.forecaster
        self.flips = res.flips
        self._update_completers()
        self._refresh_kpis(res)
        self.refresh_advisor()
        self.refresh_stash()
        self.refresh_flips()
        self.refresh_buy()
        self.refresh_shopping()
        self.refresh_watchlist()
        self._refresh_diagnostics(res)
        for alert in check_watchlist(self.db, self.league, self.by_id):
            self.notify(alert.title, alert.message)
        self.refresh_watchlist()
        src = "live" if res.market.from_network else "cached"
        err = f" · {len(res.market.errors)} category errors" if res.market.errors else ""
        self.statusBar().showMessage(f"{len(res.market.items)} items loaded ({src}){err} · F5 refresh · double-click a row to add to stash")
        if res.cache_only and (not res.last_fetch or time.time() - res.last_fetch > CACHE_TTL_SECONDS):
            self.statusBar().showMessage(f"Showing cached prices from {self.k_sync.value.text()} · fetching fresh prices…")
            QTimer.singleShot(200, lambda: self.load_market(force=False))

    def _update_completers(self) -> None:
        names = sorted(self.by_name)
        for combo in (self.stash_item, self.watch_item, self.shop_item):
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
        self.k_div.set(f"{r['exalts_per_divine']:.0f} Ex", f"{r['chaos_per_divine']:.1f} Chaos")
        self.k_chaos.set(f"{r['exalts_per_chaos']:.1f} Ex")
        rep = res.forecaster.report
        if rep.useful:
            self.k_model.set(f"+{rep.improvement_pct:.0f}% vs flat", rep.note, GREEN)
        elif rep.trained:
            self.k_model.set("Learning…", rep.note + "\nCollect more history (Settings → Background collector).", MUTED)
        else:
            self.k_model.set("Not enough data", rep.note, MUTED)
        st = res.stats
        days = st["span_hours"] / 24
        self.k_hist.set(f"{st['pulls']} pull{'' if st['pulls'] == 1 else 's'} · {days:.1f} d", f"{st['rows']} rows in local database")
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
        self.diag.setText(
            f"<p>{verdict}</p>"
            f"<table cellspacing='6'>"
            f"<tr><td style='color:{MUTED}'>Training samples</td><td>{rep.samples}</td></tr>"
            f"<tr><td style='color:{MUTED}'>Walk-forward days tested</td><td>{len(rep.fold_gains)} "
            f"(newest first: {' / '.join(f'{g:+.1f}%' for g in rep.fold_gains) or '—'})</td></tr>"
            f"<tr><td style='color:{MUTED}'>Required to activate</td><td>avg ≥ +3% and every day ≥ −1%</td></tr>"
            f"<tr><td style='color:{MUTED}'>Forecast shrink factor</td><td>×{rep.shrink:.2f} (chosen by validation)</td></tr>"
            f"<tr><td style='color:{MUTED}'>Model error, latest day</td><td>{rep.mae_model*100:.2f}% per day</td></tr>"
            f"<tr><td style='color:{MUTED}'>Flat-baseline error</td><td>{rep.mae_naive*100:.2f}% per day</td></tr>"
            f"<tr><td style='color:{MUTED}'>Direction accuracy</td><td>{rep.direction_acc*100:.0f}% (moves &gt; 2%)</td></tr>"
            f"<tr><td style='color:{MUTED}'>Items using your own history</td><td>{rep.local_history_items} (need ≥ 8 days each)</td></tr>"
            f"<tr><td style='color:{MUTED}'>Local snapshots</td><td>{st['pulls']} pull{'' if st['pulls'] == 1 else 's'} over {st['span_hours']/24:.1f} days</td></tr>"
            f"</table>"
            f"<p style='color:{MUTED}'>How it works: a gradient-boosted model learns next-day returns from the last 3 daily "
            f"returns, volatility, trade volume and price level. It is validated walk-forward on the last few days "
            f"(each test day is never seen in training). "
            f"Install the background collector so the model can learn from weeks of your own data instead of only "
            f"poe.ninja's 7-day sparklines.</p>"
        )

    # --------------------------------------------------------- context changes
    def _on_context_changed(self, *_):
        self._refresh_goal_kpi()
        self.refresh_advisor()
        self.refresh_plan()

    def _focus_search(self) -> None:
        self.tabs.setCurrentIndex(0)
        self.adv_search.setFocus()
        self.adv_search.selectAll()

    # ---------------------------------------------------------------- advisor
    def refresh_advisor(self, *_):
        if not self.market:
            return
        self.adv_view._empty_hint.set_text("No items match your stage, category or search.")
        recs = rank_for_stage(
            self.market.items, self.forecaster, self.act_combo.currentText(), self.level_spin.value(),
            self.goal_curr.currentText(), self.goal_spin.value(), self.market.rates,
            self.adv_cat.currentText(), self.adv_search.text(),
        )
        if self.adv_liquid.isChecked():
            recs = [r for r in recs if r.liquidity >= 12]
        self.recs = recs[:200]
        rows = []
        for i, rec in enumerate(self.recs, 1):
            it = rec.item
            rows.append({
                "rank": i, "name": it.name, "category": it.category, "action": rec.action,
                "ex": it.exalt_value, "chaos": it.chaos_value, "spark": it.sparkline, "_spark_sort": it.total_change_7d,
                "chg": it.total_change_7d, "fc": rec.forecast_pct, "liq": rec.liquidity, "units": rec.units_for_goal,
                "_icon": it.image_url, "_obj": rec, "_bold": i <= 3, "_tip": rec.source_hint,
            })
        self.adv_model.set_rows(rows)
        self.adv_view.sortByColumn(0, Qt.AscendingOrder)
        useful = self.forecaster.report.useful
        self.adv_hint.setText(
            f"Best things to farm & sell at <b>{self.act_combo.currentText()}</b>, ranked by value × liquidity × "
            f"how realistic they are to find at your level. "
            + ("Forecasts are active." if useful else "Forecast column is informational until the model proves itself.")
        )
        if self.recs:
            self.adv_view.selectRow(0)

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
        ch_color = GREEN if it.total_change_7d >= 0 else RED
        f = self.det_fields
        f["Chaos"].setText(fmt_ex(it.chaos_value))
        f["Signal"].setText(rec.action)
        f["24h volume"].setText((f"{it.volume_divine:,.0f}" if it.volume_divine >= 100 else f"{it.volume_divine:.2f}") + " Divine traded")
        f["Liquidity"].setText(f"{rec.liquidity:.0f} / 100")
        note = "" if self.forecaster.report.useful else "  (info only)"
        f["Forecast 24h"].setText(f"<span style='color:{fc_color}'>{rec.forecast_pct:+.1f}%</span>{note}")
        f["7 days"].setText(f"<span style='color:{ch_color}'>{it.total_change_7d:+.1f}%</span>")
        f["Sell for goal"].setText(f"{rec.units_for_goal:.1f}× to reach {self._goal_ex():.0f} Ex")
        f["Where to get"].setText(rec.source_hint)
        self.det_chart.show_item(it.name, it.exalt_value, it.sparkline, self.db.get_item_history(self.league, it.item_id))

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

    def refresh_stash(self) -> None:
        entries = self.db.get_stash(self.league)
        self._stash_loading = True
        t = self.stash_table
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
            rm = QPushButton("✕")
            rm.setObjectName("Danger")
            rm.setFixedWidth(34)
            rm.setToolTip("Remove from stash")
            rm.clicked.connect(lambda _=False, iid=e.item_id: (self.db.delete_stash(self.league, iid), self.refresh_stash()))
            t.setCellWidget(r, 6, rm)
        self._stash_loading = False
        t.setUpdatesEnabled(True)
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
        self.statusBar().showMessage(f"Applied suggested Keep reserves to {updated} crafting items")

    def _reset_keep(self) -> None:
        self.db.reset_keep(self.league)
        self.refresh_stash()
        self.statusBar().showMessage("Reset all Keep amounts to 0")

    def refresh_plan(self) -> None:
        if not self.market:
            return
        goal = self._goal_ex()
        plan = plan_sales(self.db.get_stash(self.league), self.by_id, self.forecaster, goal)
        self.k_hold.set(f"{fmt_ex(plan.holdings_ex)} Ex")
        self.k_sell.set(f"{fmt_ex(plan.sellable_ex)} Ex")
        self.k_prot.set(f"{fmt_ex(plan.protected_ex)} Ex")
        self.plan_title.setText(f"To reach <b>{goal:.0f} Exalts</b> "
                                f"({self.goal_spin.value():.0f} {self.goal_curr.currentText()}), sell in this order:")
        self.plan_model.set_rows([
            {"step": i, "qty": s.qty, "name": s.item.name, "ex": s.total_ex, "why": s.reason,
             "_icon": s.item.image_url, "_obj": s.item}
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

    # ------------------------------------------------------------------ flips
    def refresh_flips(self, *_):
        mn = self.flip_min.value()
        flips = [f for f in self.flips if f.profit_ex >= mn]
        rows = []
        for f in flips:
            first_input = f.inputs.split("× ", 1)[-1]
            it = self.by_name.get(first_input)
            rows.append({"kind": f.kind, "inputs": f.inputs, "output": f.output, "cost": f.cost_ex, "rev": f.revenue_ex,
                         "profit": f.profit_ex, "roi": f.roi_pct, "gold": f.est_gold_fee, "liq": f.liquidity, "conf": f.confidence,
                         "_icon": it.image_url if it else "", "_tip": f.recipe})
        self.flip_model.set_rows(rows)
        self.flip_empty.setText("" if rows else "No profitable conversions right now — the market is efficient at the moment.")

    # -------------------------------------------------------------- watchlist
    def _prefill_watch_threshold(self, name: str) -> None:
        it = self.by_name.get(name)
        if it:
            mult = 1.15 if self.watch_dir.currentIndex() == 0 else 0.85
            self.watch_thr.setValue(round(it.exalt_value * mult, 2))

    def _watch_add_clicked(self) -> None:
        it = self.by_name.get(self.watch_item.currentText().strip())
        if not it:
            self.statusBar().showMessage("Pick an item from the list first")
            return
        direction = "above" if self.watch_dir.currentIndex() == 0 else "below"
        self.db.add_watch(self.league, it.item_id, it.name, direction, self.watch_thr.value())
        self.refresh_watchlist()
        self.statusBar().showMessage(f"Alert added: {it.name} {direction} {self.watch_thr.value():g} Ex")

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
            t.setItem(r, 1, QTableWidgetItem(f"{'≥' if w.direction == 'above' else '≤'} {w.threshold_ex:g} Ex"))
            now = QTableWidgetItem(fmt_ex(it.exalt_value) if it else "—")
            now.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            t.setItem(r, 2, now)
            if not w.enabled:
                status = "OFF"
            elif it and ((w.direction == "above" and it.exalt_value >= w.threshold_ex) or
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
            rm = QPushButton("✕")
            rm.setObjectName("Danger")
            rm.setFixedWidth(34)
            rm.clicked.connect(lambda _=False, wid=w.watch_id: (self.db.delete_watch(wid), self.refresh_watchlist()))
            t.setCellWidget(r, 5, rm)
        t.setUpdatesEnabled(True)

    # ------------------------------------------------------------ price check
    def _on_pc_toggled(self, on: bool) -> None:
        if hasattr(self, "clip"):
            self.clip.set_enabled(on)
        self.settings.setValue("clipboard_on", on)

    def on_item_copied(self, parsed: ParsedItem) -> None:
        self.last_parsed = parsed
        if not self.market:
            self.pc_name.setText(parsed.lookup_names[0])
            self.pc_price.setText("Prices loading…")
            return
        it = match_market_item(parsed, self.market.items) if self.market else None
        self.last_parsed_item = it
        qty = parsed.stack_size
        if not it:
            self.pc_name.setText(parsed.lookup_names[0])
            self.pc_price.setText("No exchange price")
            self.pc_icon.clear()
            self.pc_icon.hide()
            self.pc_details.setText(
                f"<span style='color:{MUTED}'>Rarity: {parsed.rarity or '?'} · {parsed.item_class or ''}<br>"
                f"Only Currency-Exchange items (currency, gems, runes, cores, essences, omens…) have prices here. "
                f"For gear use the official trade site.</span>")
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
        self.pc_details.setText(
            f"Each: <b>{fmt_ex(it.exalt_value)} Ex</b> · {fmt_ex(it.chaos_value)} Chaos<br>"
            f"7 days: <span style='color:{GREEN if it.total_change_7d >= 0 else RED}'>{it.total_change_7d:+.1f}%</span> · "
            f"Liquidity {liq:.0f}/100 · Forecast {fc:+.1f}%"
            + ("" if self.forecaster.report.useful else " (info only)"))
        self.pc_add.setEnabled(True)
        self.pc_add.setText(f"＋ Add {qty} to stash")
        self.pc_watch.setEnabled(True)
        self.pc_hist_rows.insert(0, {"time": datetime.datetime.now().strftime("%H:%M:%S"), "name": it.name, "qty": qty,
                                     "each": it.exalt_value, "total": total, "_icon": it.image_url})
        self.pc_hist_rows = self.pc_hist_rows[:100]
        self.pc_hist_model.set_rows(list(self.pc_hist_rows))
        auto_note = ""
        if self.pc_autoadd.isChecked():
            self.db.add_to_stash(self.league, it.item_id, it.name, qty)
            self.refresh_stash()
            auto_note = " · Added to stash"
            self.statusBar().showMessage(f"Auto-added {qty}× {it.name} to your stash")
        self.notify(f"{it.name}" + (f" ×{qty}" if qty > 1 else ""),
                    f"{fmt_ex(total)} Ex  ({fmt_ex(it.exalt_value)} each · {it.total_change_7d:+.0f}% 7d){auto_note}")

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
        self.menu_btn.setText("✔ In application menu")
        self.statusBar().showMessage(msg)

    def _install_collector(self) -> None:
        msg = collector.install(self.league)
        self.col_status.setText("Status: " + collector.status())
        QMessageBox.information(self, "Background collector", msg + "\n\nRemove it any time from this tab or with:\n"
                                "systemctl --user disable --now poe2-market-collector.timer")

    def _remove_collector(self) -> None:
        msg = collector.uninstall()
        self.col_status.setText("Status: " + collector.status())
        self.statusBar().showMessage(msg)


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("PoE 2 Market Advisor")
    app.setDesktopFileName("poe2-market-advisor")
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(THEME)
    win = MainWindow()
    desktop_integration.save_icon(app_icon().pixmap(64, 64))
    if not ("--tray" in sys.argv and QSystemTrayIcon.isSystemTrayAvailable()):
        win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
