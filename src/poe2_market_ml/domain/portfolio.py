"""Portfolio: value the user's My Stash at live prices.

Read-only from the stash — this module never writes stash rows. The
daily history point is written by storage.record_portfolio_history,
once per day at most.
"""
from __future__ import annotations

from dataclasses import dataclass

from poe2_market_ml.data.fetcher import MarketItem
from poe2_market_ml.data.storage import StashEntry


@dataclass
class PortfolioRow:
    entry: StashEntry
    item: MarketItem | None
    value_ex: float
    share_pct: float


@dataclass
class PortfolioValue:
    total_ex: float
    total_divine: float
    rows: list[PortfolioRow]
    unpriced: list[str]


def value_portfolio(entries: list[StashEntry], by_id: dict[str, MarketItem],
                    exalts_per_divine: float) -> PortfolioValue:
    """Value each stash entry at its live Exalt price. Entries with no
    live price are listed as unpriced and count as 0, never guessed."""
    total = 0.0
    raw: list[tuple[StashEntry, MarketItem | None, float]] = []
    unpriced: list[str] = []
    for e in entries:
        it = by_id.get(e.item_id)
        if not it:
            unpriced.append(e.name)
            raw.append((e, None, 0.0))
            continue
        value = e.qty * it.exalt_value
        total += value
        raw.append((e, it, value))
    rows = [PortfolioRow(e, it, v, (100.0 * v / total) if total > 0 else 0.0)
            for e, it, v in raw]
    rows.sort(key=lambda r: r.value_ex, reverse=True)
    divine = total / exalts_per_divine if exalts_per_divine > 0 else 0.0
    return PortfolioValue(total_ex=total, total_divine=divine, rows=rows, unpriced=unpriced)
