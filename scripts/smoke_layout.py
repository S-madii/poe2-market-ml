"""Offscreen smoke check for the 0.3.2 layout + stash-sort work.

Runs the real MainWindow offscreen (QT_QPA_PLATFORM=offscreen) and checks:
  * Advisor item names are not truncated at 1280x800 and 1600x900.
  * Sorting by Signal explains itself in the hint and # shows position.
  * The Details toggle hides/shows the detail panel.
  * Stash sorting: Total desc puts the highest total first, Item A-Z is
    alphabetical, and editing Qty after sorting updates the right Total.

Usage:  QT_QPA_PLATFORM=offscreen .venv/bin/python scripts/smoke_layout.py
No image files are written: the checks assert geometry and text fit
directly. Screenshots are provided by the owner, not generated here.
Exit code 0 = all checks passed.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from poe2_market_ml.main import MainWindow
from poe2_market_ml.ui.theme import THEME

ROOT = Path(__file__).resolve().parents[1]

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f" — {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def wait_for(cond, timeout: float = 30.0, label: str = "") -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.05)
    print(f"TIMEOUT waiting for {label}")
    return False


def main() -> int:
    app = QApplication(sys.argv)
    # 0.3.3: the previous smoke run never applied the theme, so it ran
    # with light/default Qt, which hid the dark-theme clipping in the
    # detail panel. Real runs apply THEME in main().
    app.setStyleSheet(THEME)
    win = MainWindow()
    win.show()
    if not wait_for(lambda: win.market is not None, 30.0, "market load"):
        check("market loads", False, "no market after 30s")
        return 1
    check("market loads", True, f"{len(win.market.items)} items")
    # 0.7.0: the row count lives in the status bar now, not as a tooltip
    # on the Price history card. Check it right after load — later steps
    # (sales, undo) overwrite the status message with their own text.
    check("status bar shows the row count",
          "rows in local database" in win.statusBar().currentMessage(),
          win.statusBar().currentMessage()[:80])
    # ML training is background-only now; wait briefly, do not require it.
    wait_for(lambda: not win._ml_training, 15.0, "ML training")
    print(f"ML trained={win.forecaster.report.trained} useful={win.forecaster.report.useful}")

    # --- Window fits the screen (0.3.3) ------------------------------------
    # The window used to open at 1380x860 with a ~1198x1039 minimum, so on
    # a 1366x768 screen it was taller than the screen, the status bar and
    # the detail panel's buttons were off-screen, and Qt refused to shrink
    # it. Now: it must actually take the requested size, the status bar
    # must sit at the bottom, and the detail buttons must be reachable by
    # scrolling the panel to the bottom — at 1366x768, 1280x800 and even
    # 1000x600 (the minimum).
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QPushButton
    win.tabs.setCurrentIndex(0)
    QApplication.processEvents()
    win.adv_view.selectRow(0)
    QApplication.processEvents()
    for width, height in ((1366, 768), (1280, 800), (1000, 600)):
        win.resize(width, height)
        QApplication.processEvents()
        time.sleep(0.2)
        QApplication.processEvents()
        check(f"window actually fits {width}x{height}",
              win.width() == width and win.height() == height,
              f"got {win.width()}x{win.height()}")
        check(f"status bar visible at {width}x{height}",
              win.statusBar().geometry().bottom() <= win.height(),
              f"statusbar bottom={win.statusBar().geometry().bottom()}")
        sc = win.det_scroll
        bar = sc.verticalScrollBar()
        bar.setValue(bar.maximum())
        QApplication.processEvents()
        vp = sc.viewport()
        unreachable = []
        for b in sc.findChildren(QPushButton):
            if b.text() not in ("Add to stash", "Watch", "Copy"):
                continue
            p = b.mapTo(vp, QPoint(0, 0))
            if p.y() < 0 or p.y() + b.height() > vp.height():
                unreachable.append(b.text())
        check(f"detail buttons reachable by scrolling at {width}x{height}",
              not unreachable, f"unreachable={unreachable} scroll_max={bar.maximum()}")
    # Settings tab must scroll too (its content is ~780px tall).
    # 0.6.0: Profit tab is 6, Market Map 7, Portfolio 8, Settings 9.
    win.tabs.setCurrentIndex(9)
    QApplication.processEvents()
    win.resize(1366, 768)
    QApplication.processEvents()
    st = win.tabs.widget(9)
    check("settings tab scrolls at 1366x768",
          st.verticalScrollBar().maximum() > 0,
          f"scroll_max={st.verticalScrollBar().maximum()}")
    win.tabs.setCurrentIndex(0)
    QApplication.processEvents()

    # --- Advisor layout at two widths -------------------------------------
    win.tabs.setCurrentIndex(0)
    QApplication.processEvents()
    for width, height in ((1280, 800), (1600, 900)):
        win.resize(width, height)
        QApplication.processEvents()
        time.sleep(0.4)
        QApplication.processEvents()
        col_w = win.adv_view.columnWidth(1)
        fm = win.adv_view.fontMetrics()
        truncated = []
        for r in range(min(win.adv_view.model().rowCount(), 20)):
            idx = win.adv_view.model().index(r, 1)
            name = win.adv_view.model().data(idx) or ""
            # Icon (~30px) + cell padding; elision happens past this.
            if fm.horizontalAdvance(name) + 34 > col_w:
                truncated.append(name)
        check(f"advisor names fit at {width}x{height}",
              not truncated, f"item col={col_w}px truncated={truncated}")
        # 0.3.3: 7d % values like "+1106.0%" truncated to "+1106...." in
        # the 68px column. fmt_pct now drops the decimal for |v| >= 100
        # and the column is 78px — every visible value must fit whole.
        fm7 = win.adv_view.fontMetrics()
        clipped_pct = []
        for r in range(min(win.adv_view.model().rowCount(), 20)):
            for col in (6, 7):
                text = win.adv_view.model().data(win.adv_view.model().index(r, col)) or ""
                if fm7.horizontalAdvance(text) + 10 > win.adv_view.columnWidth(col):
                    clipped_pct.append((col, text))
        check(f"7d % / 24h values fit at {width}x{height}",
              not clipped_pct, f"clipped={clipped_pct}")
        # 0.7.4: the Ex/Ch columns were Fixed at 52px, so Mirror of
        # Kalandra's "499,123" showed as "499..." with no way to widen
        # it. Columns are Interactive now and fitted to their widest
        # content on load — every visible Ex/Ch value must fit whole.
        clipped_ex = []
        for r in range(min(win.adv_view.model().rowCount(), 20)):
            for col in (3, 4):
                text = win.adv_view.model().data(win.adv_view.model().index(r, col)) or ""
                if fm7.horizontalAdvance(text) + 10 > win.adv_view.columnWidth(col):
                    clipped_ex.append((col, text))
        check(f"Ex / Ch values fit at {width}x{height}",
              not clipped_ex, f"clipped={clipped_ex}")
        # Columns are user-resizable: every non-stretch Advisor column
        # is Interactive, and dragging an edge must not break sorting.
        from PySide6.QtWidgets import QHeaderView as _QHV
        _hdr = win.adv_view.horizontalHeader()
        check(f"advisor columns resizable at {width}x{height}",
              all(_hdr.sectionResizeMode(c) in (_QHV.Interactive, _QHV.Stretch)
                  for c in range(_hdr.count())),
              f"modes={[str(_hdr.sectionResizeMode(c)) for c in range(_hdr.count())]}")
        # 0.9.1: every Advisor header must fit its own text
        # (sectionSizeHint, from the header itself) — the SIGNAL /
        # CH / 7D / 7D% / FCST / LIQ headers the user circled in red
        # all clipped before this fix. The fit is header-aware now,
        # and the Item column keeps a floor instead of crushing.
        _hdr = win.adv_view.horizontalHeader()
        clipped_hdr = [c for c in range(_hdr.count())
                       if win.adv_view.columnWidth(c) < _hdr.sectionSizeHint(c)]
        check(f"advisor headers fit at {width}x{height}",
              not clipped_hdr, f"clipped={clipped_hdr}")

    # 0.9.2: the Advisor table used to show ~3 rows at 1280x760
    # because Movers and Hot took the rest of the tab. The table and
    # the two cards are now in a vertical splitter, and the table has
    # a six-row floor: at 1280x760 it must show at least 6 rows (row
    # height measured from the widget itself), and the split must be
    # draggable.
    win.resize(1280, 760)
    QApplication.processEvents()
    time.sleep(0.4)
    QApplication.processEvents()
    _row_h = win.adv_view.rowHeight(0)
    _visible = win.adv_view.viewport().height() // _row_h
    check("advisor shows 6+ rows at 1280x760",
          _visible >= 6,
          f"visible={_visible} viewport={win.adv_view.viewport().height()}px row={_row_h}px")
    _h0 = win.adv_view.height()
    _total = sum(win.adv_vsplit.sizes())
    win.adv_vsplit.setSizes([_total - 250, 250])
    QApplication.processEvents()
    check("advisor splitter moves the table",
          win.adv_view.height() < _h0,
          f"table height {_h0}px -> {win.adv_view.height()}px")
    win.adv_vsplit.setSizes([400, 160])
    QApplication.processEvents()

    # --- Detail panel values fit inside the panel (dark theme) ----------
    # Select the first row, then every value label's right edge must sit
    # inside the detail card (16px card margin) — previously "1.00",
    # "FAST SELL", "217,829 Divine traded" ran past the panel edge.
    win.adv_view.selectRow(0)
    QApplication.processEvents()
    time.sleep(0.3)
    QApplication.processEvents()
    det = win.adv_detail
    overflowing = []
    for key, lbl in win.det_fields.items():
        right = lbl.geometry().x() + lbl.width()
        if right > det.width() - 16:
            overflowing.append((key, lbl.text()[:30], right, det.width()))
    check("detail panel values fit inside the panel",
          not overflowing, f"overflowing={overflowing} panel_w={det.width()}")
    check("detail 24h volume is shortened",
          "Divine traded" not in win.det_fields["24h volume"].text(),
          win.det_fields["24h volume"].text())
    # 0.9.1: headers must still fit at 1000x600 with the detail panel
    # open — the narrowest the Advisor table gets.
    win.resize(1000, 600)
    QApplication.processEvents()
    time.sleep(0.4)
    QApplication.processEvents()
    _hdr = win.adv_view.horizontalHeader()
    clipped_hdr = [c for c in range(_hdr.count())
                   if win.adv_view.columnWidth(c) < _hdr.sectionSizeHint(c)]
    check("advisor headers fit at 1000x600 with detail open",
          not clipped_hdr, f"clipped={clipped_hdr}")
    check("advisor Item column keeps its floor at 1000x600",
          win.adv_view.columnWidth(1) >= 120,
          f"item col={win.adv_view.columnWidth(1)}px")

    # --- Sorting by Signal: hint explains it, # is position ---------------
    win.resize(1400, 860)
    QApplication.processEvents()
    win.adv_view.sortByColumn(2, Qt.AscendingOrder)
    QApplication.processEvents()
    check("sort by Signal explains rank in hint",
          "Sorted by Signal" in win.adv_hint.text(), win.adv_hint.text()[:120])
    # Rank delegate shows visual position: first visible row shows "1".
    from poe2_market_ml.ui.widgets import RankDelegate
    delegate = win.adv_view.itemDelegateForColumn(0)
    check("rank delegate is RankDelegate", isinstance(delegate, RankDelegate))
    if isinstance(delegate, RankDelegate):
        check("rank shows position in current sort",
              delegate.display_text(win.adv_view.model().index(0, 0)) == "1")

    # --- KEEP tag (0.5.2) ----------------------------------------------------
    # Chaos Orb is core currency, so its row carries a KEEP badge in the
    # last column and the same note in the detail panel; the tag is
    # advice only and does not change the rank order.
    keep_col = next(i for i, c in enumerate(win.adv_model.cols) if c.key == "keep")
    keep_rows = [r for r in range(win.adv_model.rowCount())
                 if win.adv_model.data(win.adv_model.index(r, keep_col)) == "KEEP"]
    check("KEEP tag present on core currency rows", bool(keep_rows),
          f"keep_rows={len(keep_rows)}")
    chaos_row = next((r for r in range(win.adv_model.rowCount())
                      if (win.adv_model.data(win.adv_model.index(r, 1)) or "") == "Chaos Orb"), None)
    if chaos_row is not None:
        win.adv_view.selectRow(chaos_row)
        QApplication.processEvents()
        time.sleep(0.3)
        QApplication.processEvents()
        check("Chaos Orb row is tagged KEEP",
              win.adv_model.data(win.adv_model.index(chaos_row, keep_col)) == "KEEP")
        check("detail panel shows the keep note",
              "sell only the surplus" in win.det_fields["Keep"].text(),
              win.det_fields["Keep"].text()[:80])
    else:
        check("Chaos Orb row is tagged KEEP", False, "Chaos Orb not in Advisor rows")
        check("detail panel shows the keep note", False, "Chaos Orb not in Advisor rows")
    # Keep-worthy only filter: every visible row must carry the tag.
    win.adv_keep_only.setChecked(True)
    QApplication.processEvents()
    check("keep-worthy only filter shows only KEEP rows",
          all(win.adv_model.data(win.adv_model.index(r, keep_col)) == "KEEP"
              for r in range(win.adv_model.rowCount())) and win.adv_model.rowCount() > 0,
          f"rows={win.adv_model.rowCount()}")
    win.adv_keep_only.setChecked(False)
    QApplication.processEvents()

    # --- Details toggle ----------------------------------------------------
    win.adv_details.setChecked(False)
    QApplication.processEvents()
    check("details toggle hides panel", not win.adv_detail.isVisible())
    table_w_hidden = win.adv_view.width()
    win.adv_details.setChecked(True)
    QApplication.processEvents()
    check("details toggle shows panel again",
          win.adv_detail.isVisible() and win.adv_view.width() < table_w_hidden)

    # --- Stash sorting (seed, sort, edit, clean up) -----------------------
    win.tabs.setCurrentIndex(1)
    QApplication.processEvents()
    league = win.league
    seed = [("chaos", "Chaos Orb", 10, 0), ("exalted", "Exalted Orb", 1, 0),
            ("divine", "Divine Orb", 2, 1)]
    try:
        for iid, name, qty, keep in seed:
            win.db.upsert_stash(league, iid, name, qty, keep)
        win.refresh_stash()
        QApplication.processEvents()

        def row_names():
            return [win.stash_table.item(r, 0).text()
                    for r in range(win.stash_table.rowCount())]

        win._on_stash_sort(4)  # Total: first click sorts descending
        QApplication.processEvents()
        check("stash Total desc: highest total first",
              row_names() == ["Divine Orb", "Chaos Orb", "Exalted Orb"], str(row_names()))
        win._on_stash_sort(0)  # Item: A-Z
        QApplication.processEvents()
        check("stash Item A-Z alphabetical",
              row_names() == ["Chaos Orb", "Divine Orb", "Exalted Orb"], str(row_names()))

        # Edit Qty after sorting: find the Exalted Orb row, set qty 1 -> 5.
        win._on_stash_sort(4)
        QApplication.processEvents()
        ex_row = row_names().index("Exalted Orb")
        qty_w = win.stash_table.cellWidget(ex_row, 1)
        qty_w.setValue(5)
        QApplication.processEvents()
        total_text = win.stash_table.item(ex_row, 4).text()
        db_qty = {e.item_id: e.qty for e in win.db.get_stash(league)}["exalted"]
        check("edit Qty after sorting updates the right Total",
              db_qty == 5 and total_text == "5.00",
              f"db_qty={db_qty} total_cell={total_text!r} row={ex_row}")
        # Sell plan must stay in sell order, not sortable.
        check("sell plan stays non-sortable", not win.plan_view.isSortingEnabled())
        # 0.7.2: stash Qty/Keep spin-box step arrows must be visible.
        # The theme styled the buttons without arrow images, so they
        # rendered as blank dark bars. Count gold chevron pixels in
        # the button strip of both spin boxes.
        def gold_arrow_pixels(widget):
            img = widget.grab().toImage()
            return sum(
                1 for x in range(max(0, img.width() - 20), img.width())
                for y in range(img.height())
                if (c := img.pixelColor(x, y)).red() > 150
                and c.green() > 110 and c.blue() < 110)
        keep_w = win.stash_table.cellWidget(ex_row, 2)
        check("stash Qty/Keep spin-box arrows are visible",
              gold_arrow_pixels(qty_w) > 4 and gold_arrow_pixels(keep_w) > 4,
              f"qty_gold={gold_arrow_pixels(qty_w)} keep_gold={gold_arrow_pixels(keep_w)}")
    finally:
        for iid, _name, _qty, _keep in seed:
            win.db.delete_stash(league, iid)
        win.refresh_stash()

    # --- Profit ledger (0.4.0) -------------------------------------------
    win.tabs.setCurrentIndex(6)
    QApplication.processEvents()
    check("profit tab exists", win.tabs.tabText(6) == "Profit", win.tabs.tabText(6))
    check("backfill button exists in Settings and is enabled",
          hasattr(win, "backfill_btn") and win.backfill_btn.isEnabled()
          and win.backfill_btn.text() == "Backfill history from league launch",
          getattr(win, "backfill_btn", None) and win.backfill_btn.text())
    # 0.5.1: snapshot sync row in Settings shows the last merge time.
    check("snapshot sync button and last-sync line exist in Settings",
          hasattr(win, "sync_btn") and win.sync_btn.text() == "Sync snapshots now"
          and hasattr(win, "sync_status")
          and win.sync_status.text().startswith("Last snapshot sync:"),
          getattr(win, "sync_status", None) and win.sync_status.text())
    league = win.league
    try:
        win.db.add_sale(league, "chaos", "Chaos Orb", "Currency", 10, 14.0, 12.0, sold_at=1700000000)
        win.db.add_sale(league, "chaos", "Chaos Orb", "Currency", 5, 14.0, None, sold_at=1700003600)
        win.refresh_ledger()
        QApplication.processEvents()
        check("ledger profit counts known-cost sales only",
              "20.00" in win.k_profit.value.text() or "20" in win.k_profit.value.text(),
              f"profit KPI={win.k_profit.value.text()!r}")
        check("ledger revenue counts all sales",
              "210" in win.k_revenue.value.text(), f"revenue KPI={win.k_revenue.value.text()!r}")
        check("ledger table shows both sales", win.ledger_model.rowCount() == 2,
              f"rows={win.ledger_model.rowCount()}")
        # Unknown-cost sale: profit cell must be blank, never 0.
        profit_cells = [win.ledger_model.data(win.ledger_model.index(r, 6)) or ""
                        for r in range(win.ledger_model.rowCount())]
        check("unknown-cost sale profit is blank", "" in profit_cells, str(profit_cells))
    finally:
        for sale in win.db.get_sales(league):
            win.db.delete_sale(sale.sale_id)
        win.refresh_ledger()

    # --- One-click Sold (0.5.0) -------------------------------------------
    # Seed a sellable stash, check the plan step is selectable and the
    # Sold/Undo buttons exist, then exercise the domain flow the button
    # calls (the dialog itself is a manual confirm step, so it is not
    # auto-accepted here — the domain tests cover log/undo in full).
    win.tabs.setCurrentIndex(1)
    QApplication.processEvents()
    try:
        win.db.upsert_stash(league, "chaos", "Chaos Orb", 4, 0)
        win.refresh_stash()
        win.refresh_plan()
        QApplication.processEvents()
        check("sell plan has a step for the seeded stash",
              win.plan_model.rowCount() >= 1, f"rows={win.plan_model.rowCount()}")
        win.plan_view.selectRow(0)
        QApplication.processEvents()
        step = win._selected_plan_step()
        check("selected plan step is readable for Sold",
              step is not None and step.item.name == "Chaos Orb",
              f"step={getattr(step, 'item', None)}")
        from poe2_market_ml.domain.ledger import log_plan_sale
        step_qty = step.qty
        sale = log_plan_sale(win.db, league, step, step.qty, 14.0)
        win.refresh_stash()
        win.refresh_plan()
        win.refresh_ledger()
        QApplication.processEvents()
        # The sold step is gone; any plan left is smaller than the step
        # sold (goal 50 Ex at ~14 Ex each makes the step all 4 units,
        # so the plan is usually empty after this sale).
        remaining = [r["qty"] for r in win.plan_model.rows]
        check("Sold flow logs the sale and shrinks the plan step",
              len(win.db.get_sales(league)) == 1 and sum(remaining) < step_qty,
              f"sales={len(win.db.get_sales(league))} step_qty={step_qty} plan_qtys={remaining}")
        win._last_sale = sale
        win._undo_last_sale()
        QApplication.processEvents()
        check("Undo restores the stash and the plan step",
              win.db.get_sales(league) == [] and win.plan_model.rowCount() >= 1,
              f"sales={len(win.db.get_sales(league))} plan_rows={win.plan_model.rowCount()}")
    finally:
        for sale in win.db.get_sales(league):
            win.db.delete_sale(sale.sale_id)
        win.db.delete_stash(league, "chaos")
        win.refresh_stash()
        win.refresh_plan()
        win.refresh_ledger()

    # --- Flip Finder (0.4.0) ----------------------------------------------
    win.tabs.setCurrentIndex(2)
    QApplication.processEvents()
    win.refresh_flips()
    QApplication.processEvents()
    flip_cols = [c.title for c in win.flip_model.cols]
    check("flip table has Spread and Per hour columns",
          "Spread" in flip_cols and "Per hour (est)" in flip_cols, str(flip_cols))
    check("flip rows carry spread/per-hour data",
          all(win.flip_model.rows and True for _ in [0]) and
          (not win.flip_model.rows or
           all("spread" in r and "per_hr" in r for r in win.flip_model.rows)),
          f"rows={len(win.flip_model.rows)}")
    # 0.9.2: the live chain table is gone — a loop priced at mids
    # always closes at zero, so the table could never show a working
    # loop. The tester stays: its currency lists fill from the live
    # market, and no live-table attributes remain on the window.
    check("live chain table removed, tester kept",
          not hasattr(win, "chain_model") and not hasattr(win, "chain_view")
          and not hasattr(win, "chain_verdict")
          and win.chain_start.count() > 0 and len(win.chain_hops) == 3,
          f"start options={win.chain_start.count()} hops={len(win.chain_hops)}")
    # Stale demotion: with 2h-old price ages, every shown flip must be stale-flagged.
    from poe2_market_ml.domain.planner import find_flips as _ff
    import time as _time
    stale = _ff(win.market.items, min_liquidity=0.0, min_volume_divine=0.0,
                category_ages={c: int(_time.time() - 7200)
                               for c in win.market.category_ages},
                now=_time.time())
    check("stale prices demote flips", len(stale) > 0 and all(f.stale for f in stale),
          f"stale={len(stale)} total")

    # --- Advisor farm explanation (0.4.0) ----------------------------------
    win.tabs.setCurrentIndex(0)
    QApplication.processEvents()
    win.refresh_advisor()
    QApplication.processEvents()
    check("advisor rows explain their rank",
          bool(win.recs) and all(r.farm_line and r.where for r in win.recs[:5]),
          f"recs={len(win.recs)} first={win.recs[0].farm_line if win.recs else ''}")
    check("ML KPI says info only, not a prediction",
          "Info only" in win.k_model.value.text(), win.k_model.value.text())

    # --- Market Map, Portfolio, Movers, poe2scout (0.6.0) ---------------
    win.tabs.setCurrentIndex(7)
    QApplication.processEvents()
    win.refresh_marketmap()
    QApplication.processEvents()
    from PySide6.QtWidgets import QToolButton as _QTB
    mm_tiles = [w for w in win.mm_view.findChildren(_QTB) if w.isVisible() and w.width() > 4]
    check("market map has tiles for the Currency category",
          len(mm_tiles) > 0, f"tiles={len(mm_tiles)}")
    # Treemap tiles must not overlap: the old grid layout put 2-row
    # tiles over the row below them.
    rects = [w.geometry() for w in mm_tiles]
    overlaps = []
    for i, a in enumerate(rects):
        for b in rects[i + 1:]:
            if a.intersects(b):
                overlaps.append((a, b))
    check("market map tiles do not overlap", not overlaps, f"overlaps={len(overlaps)}")
    check("market map Exalted Orb tile shows 0.0%",
          any("Exalted Orb" in w.text() and "0.0%" in w.text() for w in mm_tiles),
          f"tiles={[w.text() for w in mm_tiles if 'Exalted' in w.text()]}")
    # 0.7.1: log-scaled tiles — the top 10 by volume must be readable
    # (name + price + % on the tile), the tail grouped into one
    # smaller-items tile, and no tile may be a sliver.
    readable = [w for w in mm_tiles if w.text().count("\n") >= 2 and " Ex" in w.text()]
    check("market map top 10 tiles are readable", len(readable) >= 10,
          f"readable={len(readable)} tiles={len(mm_tiles)}")
    check("market map groups smaller items into one tile",
          any(w.text().startswith("Other") for w in mm_tiles),
          f"tiles={[w.text()[:24] for w in mm_tiles[-3:]]}")
    check("market map has no sliver tiles",
          bool(mm_tiles) and all(w.width() >= 40 and w.height() >= 30 for w in mm_tiles),
          f"smallest={min((w.width() * w.height(), w.width(), w.height()) for w in mm_tiles) if mm_tiles else None}")
    check("market map header shows category volume share",
          "% of traded volume" in win.mm_header.text(), win.mm_header.text())
    # 0.7.1: the map must hold at both window sizes and while
    # resizing between them — no overlap, top 10 readable, legend
    # clear of the tiles. (At 1000x600 the legend used to draw over
    # the bottom tile row.)
    for width, height in ((1280, 760), (1000, 600), (1280, 760)):
        win.resize(width, height)
        QApplication.processEvents()
        time.sleep(0.2)
        QApplication.processEvents()
        tiles_now = [w for w in win.mm_view.findChildren(_QTB)
                     if w.isVisible() and w.width() > 4]
        rects_now = [w.geometry() for w in tiles_now]
        overlap_now = any(a.intersects(b) for i, a in enumerate(rects_now)
                          for b in rects_now[i + 1:])
        readable_now = [w for w in tiles_now
                        if w.text().count("\n") >= 2 and " Ex" in w.text()]
        check(f"market map holds at {width}x{height}",
              not overlap_now and len(readable_now) >= 10
              and all(w.geometry().bottom() <= win.mm_view.height() for w in tiles_now),
              f"overlap={overlap_now} readable={len(readable_now)} "
              f"view_h={win.mm_view.height()}")
    mm_tiles = [w for w in win.mm_view.findChildren(_QTB) if w.isVisible() and w.width() > 4]
    if mm_tiles:
        first = mm_tiles[0]
        first.click()
        QApplication.processEvents()
        check("market map tile opens the item in the Advisor",
              win.tabs.currentIndex() == 0 and win.selected_item is not None,
              f"tab={win.tabs.currentIndex()} selected={win.selected_item}")
    win.tabs.setCurrentIndex(8)
    QApplication.processEvents()
    win.refresh_portfolio()
    QApplication.processEvents()
    check("portfolio tab exists and shows a total",
          win.tabs.tabText(8) == "Portfolio" and "Ex" in win.k_pf_total.value.text(),
          f"total={win.k_pf_total.value.text()!r}")
    check("portfolio history chart states it needs two days",
          "two days" in win.pf_chart.chart().title() or "no history" in win.pf_chart.chart().title(),
          win.pf_chart.chart().title())
    win.tabs.setCurrentIndex(0)
    QApplication.processEvents()
    win.refresh_advisor()
    QApplication.processEvents()
    check("movers list has rising and falling rows",
          any("Ex" in c[1].text() for c in win.movers_rising)
          and any("Ex" in c[1].text() for c in win.movers_falling),
          f"rising={[c[1].text()[:40] for c in win.movers_rising]} falling={[c[1].text()[:40] for c in win.movers_falling]}")
    check("movers cells have icon slots next to the text",
          all(c[0].width() == 24 and c[0].height() == 24
              for c in list(win.movers_rising) + list(win.movers_falling))
          and win.movers_trend_icon.width() == 20,
          f"trend_icon={win.movers_trend_icon.width()}x{win.movers_trend_icon.height()}")
    # 0.7.0: movers must be liquid items with sane 24h moves — no thin
    # unique at +3020% and no -95% faller.
    import re as _re
    mover_pcts = [_re.search(r"\(([-+][0-9.]+)%\)", c[1].text()) for c in
                  list(win.movers_rising) + list(win.movers_falling)]
    mover_pcts = [float(m.group(1)) for m in mover_pcts if m]
    check("movers show no launch-week junk moves",
          mover_pcts and all(abs(p) < 100 for p in mover_pcts),
          f"pcts={mover_pcts}")
    check("movers hide thin entries and say so",
          "thinly traded" in win.movers_trend.text(), win.movers_trend.text()[:100])
    check("price history card carries no tooltip",
          win.k_hist.toolTip() == "", repr(win.k_hist.toolTip()))
    check("detail panel has a poe2scout line",
          "poe2scout" in win.det_fields and win.det_fields["poe2scout"].text() != "",
          win.det_fields["poe2scout"].text()[:60])
    check("detail panel says indicators need 8 days when history is short",
          "8 days" in win.det_indicators.text(), win.det_indicators.text()[:80])

    # --- Price Check: paste, exchange ratios, map search, XP (0.5.3) -----
    win.tabs.setCurrentIndex(5)
    QApplication.processEvents()
    win.pc_paste.setPlainText(
        "Item Class: Currency\nRarity: Currency\nChaos Orb\n--------\nStack Size: 3/20\n")
    # Find the "Check pasted item" button and press it.
    from PySide6.QtWidgets import QPushButton as _PB
    for b in win.findChildren(_PB):
        if b.text() == "Check pasted item":
            b.click()
            break
    QApplication.processEvents()
    check("pasted Chaos Orb is priced",
          "Chaos Orb" in win.pc_name.text() and "Ex" in win.pc_price.text(),
          f"name={win.pc_name.text()} price={win.pc_price.text()}")
    check("price check says how sure the match is",
          "Exact match" in win.pc_details.text(), win.pc_details.text()[:80])
    win.refresh_exchange()
    QApplication.processEvents()
    check("exchange table has currency rows",
          win.ex_model.rowCount() > 0, f"rows={win.ex_model.rowCount()}")
    check("exchange anchors show Divine rate",
          "1 Divine =" in win.ex_anchors.text(), win.ex_anchors.text())
    win.map_search.setText("Waystone")
    QApplication.processEvents()
    check("Waystone search says no map prices",
          "not traded on the Currency Exchange" in win.map_result.text(),
          win.map_result.text())
    win.map_search.setText("Chaos Orb")
    QApplication.processEvents()
    check("map search prices a matching exchange item",
          "Chaos Orb" in win.map_result.text() and "Ex" in win.map_result.text(),
          win.map_result.text())
    # QSettings persists XP entries between runs, so reset them first:
    # otherwise a second smoke run starts with entries already logged.
    win._xp_entries = []
    win._save_xp_entries()
    win._refresh_xp_summary()
    win.xp_level.setValue(55)
    win.xp_pct.setValue(10.0)
    for b in win.findChildren(_PB):
        if b.text() == "Log XP":
            b.click()
            break
    QApplication.processEvents()
    check("XP log records one entry and asks for a second",
          len(win._xp_entries) == 1 and "twice" in win.xp_summary.text(),
          f"entries={len(win._xp_entries)} summary={win.xp_summary.text()}")

    # --- Clipping audit (0.7.0) ------------------------------------------
    # The 0.6.0 smoke run passed while the Price Check tab was visibly
    # broken: buttons squeezed to 8px tall, labels cut in half. A layout
    # that cannot fit its content shrinks widgets below their minimum
    # size hint, so check every visible button, label, line edit and
    # text edit on every tab, at both window sizes, against its own
    # minimum height. Scroll areas are the fix for tall tabs, not
    # smaller fonts.
    from PySide6.QtWidgets import QLabel as _QL, QLineEdit as _LE, QPlainTextEdit as _PTE
    from PySide6.QtWidgets import QToolButton as _TB
    for width, height in ((1280, 760), (1000, 600)):
        win.resize(width, height)
        QApplication.processEvents()
        time.sleep(0.2)
        QApplication.processEvents()
        clipped = []
        for idx in range(win.tabs.count()):
            win.tabs.setCurrentIndex(idx)
            QApplication.processEvents()
            tab = win.tabs.widget(idx)
            for w in list(tab.findChildren(_PB)) + list(tab.findChildren(_TB)):
                # Treemap tiles are sized by volume, not by content;
                # tiny tiles carry no text (see TreemapView) and are
                # checked for overlap separately, not for height.
                if w.parent() is not None and type(w.parent()).__name__ == "TreemapView":
                    # A tile's text is N lines; it needs N line heights
                    # plus the button padding, or the last line clips.
                    # (This is what caught the 3-line tile at 1000x600:
                    # a 52px tile showed 3 lines that needed ~59px.)
                    if w.text():
                        lines = w.text().count("\n") + 1
                        icon_h = w.iconSize().height() if not w.icon().isNull() else 0
                        need = lines * w.fontMetrics().height() + icon_h + 8
                        if w.height() < need - 1:
                            clipped.append(f"{win.tabs.tabText(idx)} tile {w.text()[:20]!r} h={w.height()} need={need}")
                    continue
                if w.isVisible() and w.text() and w.height() < w.minimumSizeHint().height() - 1:
                    clipped.append(f"{win.tabs.tabText(idx)} button {w.text()!r} h={w.height()} min={w.minimumSizeHint().height()}")
            for w in tab.findChildren(_QL):
                if w.isVisible() and w.text() and not w.wordWrap():
                    need = w.fontMetrics().height()
                    if w.height() < need - 1:
                        clipped.append(f"{win.tabs.tabText(idx)} label {w.text()[:30]!r} h={w.height()} need={need}")
            for w in list(tab.findChildren(_LE)) + list(tab.findChildren(_PTE)):
                if w.isVisible() and w.height() < w.minimumSizeHint().height() - 1:
                    clipped.append(f"{win.tabs.tabText(idx)} {type(w).__name__} h={w.height()} min={w.minimumSizeHint().height()}")
        check(f"no clipped controls at {width}x{height}", not clipped, "; ".join(clipped[:5]))

    print()
    print("FAILURES:" if failures else "ALL CHECKS PASSED", failures or "")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
