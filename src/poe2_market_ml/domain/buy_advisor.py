"""BUY DIP screener and Shopping List -> Sell Plan calculator."""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

from poe2_market_ml.data.fetcher import MarketItem
from poe2_market_ml.data.storage import ShoppingEntry
from poe2_market_ml.domain.ml_engine import PriceForecaster, liquidity_score


@dataclass
class BuyOpportunity:
    item: MarketItem
    avg_7d_ex: float
    high_7d_ex: float
    vs_avg_pct: float        # negative = cheaper than 7d average (good buy)
    vs_high_pct: float       # negative = below 7d peak
    liquidity: float
    forecast_pct: float
    buy_score: float
    verdict: str             # STRONG DIP | DIP | FAIR | HIGH | ILLIQUID


@dataclass
class ShoppingSummary:
    total_ex: float
    total_chaos: float
    dip_count: int
    high_count: int
    unpriced: list[str]


def _sparkline_prices_ex(item: MarketItem) -> list[float]:
    """Reconstruct implied 7-day Exalt price series from poe.ninja cumulative % sparkline."""
    spark = item.sparkline
    if len(spark) < 2 or item.exalt_value <= 0:
        return [item.exalt_value] if item.exalt_value > 0 else []
    last = 1.0 + spark[-1] / 100.0
    if last <= 0.01:
        return [item.exalt_value]
    return [max(0.0, item.exalt_value * (1.0 + p / 100.0) / last) for p in spark]


def evaluate_buy(
    item: MarketItem,
    forecaster: PriceForecaster,
    max_log_vol: float,
) -> BuyOpportunity:
    prices = _sparkline_prices_ex(item)
    avg_7d = statistics.median(prices) if prices else item.exalt_value
    high_7d = max(prices) if prices else item.exalt_value
    vs_avg = ((item.exalt_value / avg_7d - 1.0) * 100.0) if avg_7d > 0 else 0.0
    vs_high = ((item.exalt_value / high_7d - 1.0) * 100.0) if high_7d > 0 else 0.0
    liq = liquidity_score(item, max_log_vol)
    fc = forecaster.forecast_pct(item.item_id)
    useful = forecaster.report.useful

    if liq < 20.0:
        verdict = "ILLIQUID"
    elif vs_avg <= -12.0 and (not useful or fc >= -2.0):
        verdict = "STRONG DIP"
    elif vs_avg <= -5.0:
        verdict = "DIP"
    elif vs_avg >= 12.0:
        verdict = "HIGH"
    else:
        verdict = "FAIR"

    discount = max(0.0, -vs_avg)
    trend_bonus = max(-10.0, min(15.0, fc)) if useful else 0.0
    score = (discount * 1.4 + max(0.0, -vs_high) * 0.4 + trend_bonus) * (0.25 + liq / 100.0)

    return BuyOpportunity(
        item=item,
        avg_7d_ex=round(avg_7d, 4),
        high_7d_ex=round(high_7d, 4),
        vs_avg_pct=round(vs_avg, 1),
        vs_high_pct=round(vs_high, 1),
        liquidity=liq,
        forecast_pct=round(fc, 1),
        buy_score=round(score, 2),
        verdict=verdict,
    )


def find_buy_opportunities(
    items: list[MarketItem],
    forecaster: PriceForecaster,
    min_liquidity: float = 25.0,
    category_filter: str = "All",
    search: str = "",
) -> list[BuyOpportunity]:
    max_log_vol = max((math.log1p(max(0.0, it.volume_divine)) for it in items), default=1.0)
    q = search.strip().lower()
    out: list[BuyOpportunity] = []

    for it in items:
        if it.item_id == "exalted":
            continue
        if category_filter != "All" and it.category != category_filter:
            continue
        if q and q not in it.name.lower():
            continue
        opp = evaluate_buy(it, forecaster, max_log_vol)
        if opp.liquidity < min_liquidity:
            continue
        out.append(opp)

    out.sort(key=lambda o: (o.buy_score, -o.vs_avg_pct), reverse=True)
    return out


def summarize_shopping_list(
    entries: list[ShoppingEntry],
    by_id: dict[str, MarketItem],
    forecaster: PriceForecaster,
) -> tuple[ShoppingSummary, list[tuple[ShoppingEntry, BuyOpportunity | None]]]:
    max_log_vol = max((math.log1p(max(0.0, it.volume_divine)) for it in by_id.values()), default=1.0)
    total_ex = total_chaos = 0.0
    dips = highs = 0
    unpriced: list[str] = []
    rows: list[tuple[ShoppingEntry, BuyOpportunity | None]] = []

    for e in entries:
        it = by_id.get(e.item_id)
        if not it:
            unpriced.append(e.name)
            rows.append((e, None))
            continue
        opp = evaluate_buy(it, forecaster, max_log_vol)
        total_ex += it.exalt_value * e.qty
        total_chaos += it.chaos_value * e.qty
        if opp.verdict in ("STRONG DIP", "DIP"):
            dips += 1
        elif opp.verdict == "HIGH":
            highs += 1
        rows.append((e, opp))

    return ShoppingSummary(total_ex, total_chaos, dips, highs, unpriced), rows
