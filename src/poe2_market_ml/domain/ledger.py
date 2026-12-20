"""Realised-profit ledger (0.4.0).

Records sales the user actually made — not forecasts, not paper value.
A sale is: item, qty, price sold at, cost basis if known (what they paid,
or 0 when it was farmed for free — cost 0 is *known*, cost None is
*unknown* and must never be silently treated as free).

Profit is only computed where the cost is known; sales with unknown cost
contribute revenue but never profit, and the summaries say so plainly.
All money is in Exalts (the app's canonical unit); Chaos prices are
converted by the caller using the live exalts_per_chaos rate, if given.
"""
from __future__ import annotations

import datetime
from dataclasses import dataclass


@dataclass
class SaleRecord:
    sale_id: int = 0
    sold_at: int = 0  # unix seconds
    league: str = ""
    item_id: str = ""
    name: str = ""
    category: str = ""
    qty: int = 0
    price_each_ex: float = 0.0
    cost_each_ex: float | None = None  # None = unknown, 0.0 = farmed for free
    notes: str = ""

    @property
    def revenue_ex(self) -> float:
        return self.qty * self.price_each_ex

    @property
    def cost_ex(self) -> float | None:
        return None if self.cost_each_ex is None else self.qty * self.cost_each_ex

    @property
    def profit_ex(self) -> float | None:
        return None if self.cost_each_ex is None else self.qty * (self.price_each_ex - self.cost_each_ex)

    @property
    def cost_known(self) -> bool:
        return self.cost_each_ex is not None

    @property
    def day(self) -> str:
        return datetime.datetime.fromtimestamp(self.sold_at).strftime("%Y-%m-%d") if self.sold_at else ""


def validate_sale(sale: SaleRecord) -> None:
    """Raise ValueError with a plain reason for an unusable sale."""
    if not sale.name.strip():
        raise ValueError("Sale needs an item name.")
    if sale.qty <= 0:
        raise ValueError("Sale quantity must be at least 1.")
    if sale.price_each_ex < 0:
        raise ValueError("Sale price cannot be negative.")
    if sale.cost_each_ex is not None and sale.cost_each_ex < 0:
        raise ValueError("Cost basis cannot be negative.")


@dataclass
class LedgerSummary:
    sales: int = 0
    revenue_ex: float = 0.0
    profit_ex: float = 0.0  # known-cost sales only
    profit_known_sales: int = 0
    unknown_cost_sales: int = 0
    by_category: dict = None  # category -> {"revenue": x, "profit": y|None, "sales": n}
    by_day: dict = None  # YYYY-MM-DD -> {"revenue": x, "profit": y|None, "sales": n}

    def __post_init__(self):
        if self.by_category is None:
            self.by_category = {}
        if self.by_day is None:
            self.by_day = {}


def summarize_sales(sales: list[SaleRecord]) -> LedgerSummary:
    out = LedgerSummary(sales=len(sales))
    for s in sales:
        out.revenue_ex += s.revenue_ex
        if s.profit_ex is not None:
            out.profit_ex += s.profit_ex
            out.profit_known_sales += 1
        else:
            out.unknown_cost_sales += 1
        cat = s.category or "Unknown"
        bucket = out.by_category.setdefault(cat, {"revenue": 0.0, "profit": 0.0, "sales": 0, "profit_known": 0})
        bucket["revenue"] += s.revenue_ex
        bucket["sales"] += 1
        if s.profit_ex is not None:
            bucket["profit"] += s.profit_ex
            bucket["profit_known"] += 1
        day = out.by_day.setdefault(s.day or "unknown", {"revenue": 0.0, "profit": 0.0, "sales": 0})
        day["revenue"] += s.revenue_ex
        day["sales"] += 1
        if s.profit_ex is not None:
            day["profit"] += s.profit_ex
    return out


def log_plan_sale(db, league: str, step, qty: int, price_each_ex: float,
                  cost_each_ex: float | None = None, notes: str = "") -> SaleRecord:
    """Log one sell-plan step as a sale and take it out of the stash.

    This is the one-click Sold flow (0.5.0): the sale goes to the ledger,
    the sold units leave the stash, and the next plan recompute drops or
    shrinks the step — the step is done because its units are gone, not
    because a flag says so. Cost stays unknown unless the caller knows
    it; unknown cost is never turned into 0, so profit stays blank.
    Raises ValueError for a bad qty/price or for selling more than the
    sellable units (qty minus Keep) in the stash.
    """
    import time as _time

    item = step.item
    if qty <= 0:
        raise ValueError("Sale quantity must be at least 1.")
    if qty > step.qty:
        raise ValueError(f"Plan step is only {step.qty}× {item.name}.")
    if price_each_ex < 0:
        raise ValueError("Sale price cannot be negative.")
    if cost_each_ex is not None and cost_each_ex < 0:
        raise ValueError("Cost basis cannot be negative.")
    sellable = None
    for entry in db.get_stash(league):
        if entry.item_id == item.item_id:
            sellable = entry.qty - min(entry.keep_qty, entry.qty)
            break
    if sellable is None:
        raise ValueError(f"{item.name} is not in your stash.")
    if qty > sellable:
        raise ValueError(f"Only {sellable}× {item.name} can be sold — the rest is kept.")
    sale_id = db.add_sale(league, item.item_id, item.name, item.category, qty,
                          float(price_each_ex), cost_each_ex, notes,
                          sold_at=int(_time.time()))
    db.add_to_stash(league, item.item_id, item.name, -qty)
    return SaleRecord(sale_id=sale_id, sold_at=int(_time.time()), league=league,
                      item_id=item.item_id, name=item.name, category=item.category,
                      qty=qty, price_each_ex=float(price_each_ex),
                      cost_each_ex=cost_each_ex, notes=notes)


def undo_sale(db, league: str, sale_id: int) -> SaleRecord | None:
    """Undo a logged sale: remove it from the ledger and put its units
    back in the stash. Returns the restored sale, or None when the sale
    id is not in the ledger. Adding back is capped by add_to_stash, which
    never drops a stash qty below 0 (adding back can only raise it)."""
    sale = db.get_sale(sale_id)
    if sale is None:
        return None
    db.delete_sale(sale_id)
    db.add_to_stash(league, sale.item_id, sale.name, sale.qty)
    return sale


def profit_per_item(sales: list[SaleRecord]) -> list[tuple[str, float, float, int]]:
    """(name, revenue, profit|None, sales) sorted by profit desc (unknown-cost last)."""
    agg: dict[str, dict] = {}
    for s in sales:
        b = agg.setdefault(s.name, {"revenue": 0.0, "profit": 0.0, "known": False, "sales": 0})
        b["revenue"] += s.revenue_ex
        b["sales"] += 1
        if s.profit_ex is not None:
            b["profit"] += s.profit_ex
            b["known"] = True
    rows = [(n, b["revenue"], b["profit"] if b["known"] else None, b["sales"]) for n, b in agg.items()]
    rows.sort(key=lambda r: (r[2] is None, -(r[2] or 0.0)))
    return rows
