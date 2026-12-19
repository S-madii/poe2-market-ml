"""Export stash / sell plan / flips / watchlist to CSV or JSON.

Exports are plain files the user chooses; nothing is uploaded anywhere.
All values are the same live prices the app already shows.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Iterable, Mapping


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> Path:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        for row in rows:
            w.writerow({k: row.get(k, "") for k in fieldnames})
    return path


def _write_json(path: Path, rows: list[dict]) -> Path:
    path.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def export_rows(path: Path, rows: list[dict], fieldnames: list[str]) -> Path:
    """Write rows as CSV (.csv) or JSON (.json, default for other suffixes)."""
    if path.suffix.lower() == ".csv":
        return _write_csv(path, fieldnames, rows)
    return _write_json(path, rows)


def stash_rows(entries: Iterable, by_id: Mapping) -> tuple[list[dict], list[str]]:
    fields = ["item", "qty", "keep_qty", "each_ex", "total_ex"]
    rows = []
    for e in entries:
        it = by_id.get(e.item_id)
        each = it.exalt_value if it else 0.0
        rows.append({
            "item": e.name, "qty": e.qty, "keep_qty": e.keep_qty,
            "each_ex": round(each, 4), "total_ex": round(each * e.qty, 4),
        })
    return rows, fields


def sell_plan_rows(plan) -> tuple[list[dict], list[str]]:
    fields = ["step", "item", "qty", "total_ex", "reason"]
    rows = [
        {"step": i, "item": s.item.name, "qty": s.qty,
         "total_ex": round(s.total_ex, 4), "reason": s.reason}
        for i, s in enumerate(plan.steps, 1)
    ]
    return rows, fields


def flip_rows(flips: Iterable) -> tuple[list[dict], list[str]]:
    fields = ["type", "inputs", "output", "cost_ex", "value_ex", "profit_ex",
              "roi_pct", "gold_fee_estimate", "liquidity", "confidence"]
    rows = [
        {"type": f.kind, "inputs": f.inputs, "output": f.output,
         "cost_ex": round(f.cost_ex, 4), "value_ex": round(f.revenue_ex, 4),
         "profit_ex": round(f.profit_ex, 4), "roi_pct": round(f.roi_pct, 1),
         "gold_fee_estimate": f.est_gold_fee, "liquidity": f.liquidity,
         "confidence": f.confidence}
        for f in flips
    ]
    return rows, fields
