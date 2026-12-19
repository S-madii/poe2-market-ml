"""Offscreen smoke check for the 0.3.2 layout + stash-sort work.

Runs the real MainWindow offscreen (QT_QPA_PLATFORM=offscreen) and checks:
  * Advisor item names are not truncated at 1280x800 and 1600x900.
  * Sorting by Signal explains itself in the hint and # shows position.
  * The Details toggle hides/shows the detail panel.
  * Stash sorting: Total desc puts the highest total first, Item A-Z is
    alphabetical, and editing Qty after sorting updates the right Total.

Usage:  QT_QPA_PLATFORM=offscreen .venv/bin/python scripts/smoke_layout.py
Screenshots: docs/screenshots/advisor-1280.png, advisor-1600.png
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

ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "docs" / "screenshots"
SHOTS.mkdir(parents=True, exist_ok=True)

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
    win = MainWindow()
    win.show()
    if not wait_for(lambda: win.market is not None, 30.0, "market load"):
        check("market loads", False, "no market after 30s")
        return 1
    check("market loads", True, f"{len(win.market.items)} items")
    # ML training is background-only now; wait briefly, do not require it.
    wait_for(lambda: not win._ml_training, 15.0, "ML training")
    print(f"ML trained={win.forecaster.report.trained} useful={win.forecaster.report.useful}")

    # --- Advisor layout at two widths -------------------------------------
    win.tabs.setCurrentIndex(0)
    QApplication.processEvents()
    for width, height, shot in ((1280, 800, "advisor-1280.png"), (1600, 900, "advisor-1600.png")):
        win.resize(width, height)
        QApplication.processEvents()
        time.sleep(0.4)
        QApplication.processEvents()
        win.grab().save(str(SHOTS / shot))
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
              not truncated, f"item col={col_w}px truncated={truncated} shot={shot}")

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
    finally:
        for iid, _name, _qty, _keep in seed:
            win.db.delete_stash(league, iid)
        win.refresh_stash()

    print()
    print("FAILURES:" if failures else "ALL CHECKS PASSED", failures or "")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
