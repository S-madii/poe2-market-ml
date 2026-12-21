"""Sell planner, flip finder and watchlist alert checks."""
from __future__ import annotations

import math
import re
import statistics
import time
from dataclasses import dataclass

from poe2_market_ml.data.fetcher import MarketItem
from poe2_market_ml.domain.indicators import change_24h as change_24h_for
from poe2_market_ml.domain.ml_engine import PriceForecaster, liquidity_score
from poe2_market_ml.data.storage import MarketDatabase, StashEntry

ALERT_COOLDOWN = 6 * 3600


# ======================================================================= planner
@dataclass
class SellStep:
    item: MarketItem
    qty: int
    total_ex: float
    reason: str


@dataclass
class SellPlan:
    steps: list[SellStep]
    goal_ex: float
    planned_ex: float
    holdings_ex: float
    sellable_ex: float
    protected_ex: float
    unpriced: list[str]

    @property
    def shortfall_ex(self) -> float:
        return max(0.0, self.goal_ex - self.planned_ex)


def plan_sales(
    stash: list[StashEntry],
    by_id: dict[str, MarketItem],
    forecaster: PriceForecaster,
    goal_ex: float,
) -> SellPlan:
    # 0.7.7: on a market-shock day, or for an item named in the latest
    # patch notes, the forecast is unreliable and the plan falls back
    # to liquidity-only ordering (priority = -liq * 0.5, reasons from
    # liquidity alone) — the same fallback as a model that never proved
    # itself. The priority formula keeps working either way: with fc
    # forced to 0.0 it reduces to the liquidity term.
    active = forecaster.report.forecasts_active
    max_log_vol = max((math.log1p(max(0.0, it.volume_divine)) for it in by_id.values()), default=1.0)
    holdings = sellable_total = protected = 0.0
    candidates: list[tuple[float, MarketItem, int, str]] = []
    unpriced: list[str] = []

    for e in stash:
        it = by_id.get(e.item_id)
        if not it:
            unpriced.append(e.name)
            continue
        holdings += e.qty * it.exalt_value
        keep = min(e.keep_qty, e.qty)
        protected += keep * it.exalt_value
        sellable = e.qty - keep
        if sellable <= 0:
            continue
        sellable_total += sellable * it.exalt_value
        liq = liquidity_score(it, max_log_vol)
        use_fc = active and not forecaster.is_patch_flagged(it.item_id)
        fc = forecaster.forecast_pct(it.item_id) if use_fc else 0.0
        # lower = sell earlier. Falling + liquid first, rising / illiquid last.
        priority = fc * 2.0 - liq * 0.5
        if use_fc and fc <= -3:
            reason = f"Forecast {fc:+.1f}% - sell before it drops"
        elif use_fc and fc >= 3:
            reason = f"Forecast {fc:+.1f}% - sold last (rising)"
        elif liq >= 45:
            reason = "Very liquid - sells instantly"
        elif liq < 12:
            reason = "Illiquid - may take time to fill"
        else:
            reason = "Steady market"
        candidates.append((priority, it, sellable, reason))

    candidates.sort(key=lambda c: c[0])
    steps: list[SellStep] = []
    remaining = goal_ex
    for _, it, sellable, reason in candidates:
        if remaining <= 0:
            break
        units = min(sellable, max(1, math.ceil(remaining / it.exalt_value)))
        if it.exalt_value * units < 0.05:
            continue
        total = units * it.exalt_value
        steps.append(SellStep(it, units, total, reason))
        remaining -= total

    planned = sum(s.total_ex for s in steps)
    return SellPlan(steps, goal_ex, planned, holdings, sellable_total, protected, unpriced)


# ================================================================== flip finder
@dataclass
class Flip:
    kind: str
    recipe: str
    inputs: str
    output: str
    cost_ex: float
    revenue_ex: float
    liquidity: float
    confidence: str
    est_gold_fee: int = 0
    # 0.4.0: spread / buy / sell are the same numbers as cost/revenue, made
    # explicit so the UI and export can show them without re-deriving them;
    # per_hour_ex is an *estimate* (None = volume too thin to estimate),
    # stale means at least one price feeding the flip is older than the
    # stale threshold — the flip is demoted, never silently trusted.
    spread_pct: float = 0.0
    buy_ex: float = 0.0
    sell_ex: float = 0.0
    volume_divine: float = 0.0  # min daily volume (Divine) of input/output
    per_hour_ex: float | None = None
    stale: bool = False
    is_gamble: bool = False

    def __post_init__(self) -> None:
        if not self.spread_pct:
            self.spread_pct = self.roi_pct
        if not self.buy_ex:
            self.buy_ex = self.cost_ex
        if not self.sell_ex:
            self.sell_ex = self.revenue_ex

    @property
    def profit_ex(self) -> float:
        return self.revenue_ex - self.cost_ex

    @property
    def roi_pct(self) -> float:
        return (self.profit_ex / self.cost_ex * 100.0) if self.cost_ex > 0 else 0.0

    @property
    def gold_per_ex_profit(self) -> float:
        return (self.est_gold_fee / self.profit_ex) if self.profit_ex > 0 else float("inf")

    @property
    def rank_score(self) -> float:
        """Profit after realistic costs, weighted by how repeatable it is.

        Gold fees are in Gold, not Exalts, and poe.ninja does not expose
        GGG's exact fee formula — so the fee is *not* converted and
        deducted from profit_ex (that would invent a Gold->Ex rate). It
        is shown alongside, and a flip whose estimated Gold fee is huge
        relative to its Ex profit is demoted here instead: a flip that
        costs 10,000 Gold to make 0.5 Ex is not the same as one that
        costs 400 Gold. Gambles (Essence/Soul-Core rerolls, median
        outcome) are halved — a median is not a guaranteed profit.
        """
        score = self.profit_ex * (0.3 + self.liquidity / 100.0)
        if self.gold_per_ex_profit > 5000:
            score *= 0.5
        if self.is_gamble:
            score *= 0.5
        if self.stale:
            score *= 0.25
        return score


GOLD_FEE_NOTE = (
    "~Gold is a rough estimate only — poe.ninja does not expose GGG's exact "
    "Gold fee formula. It is NOT deducted from the profit shown; verify the "
    "real fee in-game before trading."
)


def _estimate_gold_fee(input_qty: int, cost_ex: float, kind: str) -> int:
    """Rough Currency Exchange Gold fee estimate (poe.ninja does not expose exact GGG fees)."""
    base_per_unit = 150 if "Shard" in kind else 400
    return int(round(input_qty * base_per_unit + cost_ex * 120))


@dataclass
class NetWorth:
    holdings_ex: float
    sellable_ex: float
    protected_ex: float
    unpriced: list[str]
    by_category: dict[str, float]  # category -> holdings value in Ex


def compute_net_worth(
    stash: list[StashEntry],
    by_id: dict[str, MarketItem],
) -> NetWorth:
    """Total stash value, split into sellable / kept, with a per-category breakdown."""
    holdings = sellable = protected = 0.0
    by_category: dict[str, float] = {}
    unpriced: list[str] = []
    for e in stash:
        it = by_id.get(e.item_id)
        if not it:
            unpriced.append(e.name)
            continue
        value = e.qty * it.exalt_value
        holdings += value
        keep = min(e.keep_qty, e.qty)
        protected += keep * it.exalt_value
        sellable += (e.qty - keep) * it.exalt_value
        by_category[it.category] = by_category.get(it.category, 0.0) + value
    by_category = dict(sorted(by_category.items(), key=lambda kv: kv[1], reverse=True))
    return NetWorth(holdings, sellable, protected, unpriced, by_category)


SHARD_RECIPES = {
    # verified: 10 shards auto-combine into 1 orb in PoE 2
    "Chance Shard": "Orb of Chance",
    "Transmutation Shard": "Orb of Transmutation",
    "Regal Shard": "Regal Orb",
    "Artificer's Shard": "Artificer's Orb",
}
# Greater -> Perfect is NOT included: market prices (3x ~1 Ex vs ~270 Ex) prove it is not a bench recipe.
RUNE_TIERS = ["Lesser ", "", "Greater "]
SUSPICIOUS_ROI = 300.0  # real, repeatable recipes get arbitraged away long before this
ESSENCE_TIERS = ["Lesser ", "", "Greater ", "Perfect "]


def _units_per_day(item: MarketItem) -> float:
    """Units traded per day, from poe.ninja volume (Divine/day) / price (Divine/unit).

    volume_divine is the 24h traded value in Divine; dividing by the
    item's own Divine price gives units/day. Returns 0 when either is 0.
    """
    if item.primary_value_divine <= 0:
        return 0.0
    return max(0.0, item.volume_divine) / item.primary_value_divine


def _per_hour_ex(profit_ex: float, input_item: MarketItem, units_per_flip: int) -> float | None:
    """Estimated Ex profit per hour if you repeated this flip all day.

    Flips/hour = (units traded per day / units per flip) / 24, capped at
    10/hour — beyond that the market would move against you, and the
    estimate would be fantasy. None when volume is too thin to support
    even one flip every 10 hours: no estimate is better than a fake one.
    """
    flips_per_day = _units_per_day(input_item) / max(1, units_per_flip)
    flips_per_hour = min(flips_per_day / 24.0, 10.0)
    if flips_per_hour < 0.1:
        return None
    return profit_ex * flips_per_hour


def find_flips(items: list[MarketItem], min_profit_ex: float = 0.5, min_roi: float = 5.0,
               min_liquidity: float = 12.0, min_volume_divine: float = 0.5,
               category_ages: dict | None = None, now: float | None = None,
               stale_after_seconds: float = 3600.0) -> list[Flip]:
    """Flips ranked by profit after realistic costs (see Flip.rank_score).

    A flip is shown only if it clears *all* thresholds: profit, spread
    (ROI), liquidity, and daily volume. Thin-volume and stale-price flips
    are hidden/demoted, not shown as if they were as good as liquid ones.
    Gold fees are estimates (see GOLD_FEE_NOTE) — shown, never converted
    into Exalts and deducted, because no Gold->Ex rate exists.
    """
    from poe2_market_ml.config import FLIP_STALE_AFTER_SECONDS

    stale_after_seconds = stale_after_seconds or FLIP_STALE_AFTER_SECONDS
    now = time.time() if now is None else now
    by_name = {it.name: it for it in items}
    max_log_vol = max((math.log1p(max(0.0, it.volume_divine)) for it in items), default=1.0)
    liq = lambda it: liquidity_score(it, max_log_vol)  # noqa: E731

    def is_stale(*its: MarketItem) -> bool:
        if not category_ages:
            return False
        return any(now - category_ages.get(it.category, now) > stale_after_seconds for it in its)

    flips: list[Flip] = []

    # 1) Shards -> orb
    for shard_name, orb_name in SHARD_RECIPES.items():
        s, o = by_name.get(shard_name), by_name.get(orb_name)
        if s and o:
            profit = o.exalt_value - 10 * s.exalt_value
            flips.append(Flip("Shards", "10 shards auto-combine", f"10× {shard_name}", f"1× {orb_name}",
                              10 * s.exalt_value, o.exalt_value, min(liq(s), liq(o)), "High",
                              volume_divine=min(s.volume_divine, o.volume_divine),
                              per_hour_ex=_per_hour_ex(profit, s, 10), stale=is_stale(s, o)))

    # 2) Rune upgrades: 3 of a tier -> 1 of the next tier (Reforging Bench)
    rune_bases = set()
    for it in items:
        if it.category == "Runes":
            m = re.match(r"^(Lesser |Greater |Perfect )?([A-Z][a-z]+) Rune$", it.name)
            if m:
                rune_bases.add(m.group(2))
    for base in rune_bases:
        for lo, hi in zip(RUNE_TIERS[:-1], RUNE_TIERS[1:]):
            a, b = by_name.get(f"{lo}{base} Rune"), by_name.get(f"{hi}{base} Rune")
            if a and b:
                profit = b.exalt_value - 3 * a.exalt_value
                flips.append(Flip("Rune upgrade", "Reforging Bench 3 → 1 higher tier",
                                  f"3× {a.name}", f"1× {b.name}", 3 * a.exalt_value, b.exalt_value,
                                  min(liq(a), liq(b)), "Medium - check bench",
                                  volume_divine=min(a.volume_divine, b.volume_divine),
                                  per_hour_ex=_per_hour_ex(profit, a, 3), stale=is_stale(a, b)))

    # 3) Essence reroll: 3 essences -> 1 random essence (EV, assumes same-tier pool)
    for tier in ESSENCE_TIERS:
        pool = [
            it for it in items
            if it.category == "Essences" and it.name.startswith(f"{tier}Essence of")
            and not any(k in it.name.lower() for k in ("hysteria", "horror", "delirium", "insanity", "abyss", "breach"))
        ]
        if len(pool) < 4:
            continue
        ev = statistics.median(p.exalt_value for p in pool)  # median: robust to outliers
        for e in pool:
            profit = ev - 3 * e.exalt_value
            flips.append(Flip("Essence reroll (gamble)", "Reforging Bench 3 → 1 random",
                              f"3× {e.name}", f"Random {tier.strip() or 'normal'} essence (median {ev:.1f} Ex)",
                              3 * e.exalt_value, ev, liq(e), "Low - median gamble, not expected value",
                              volume_divine=e.volume_divine,
                              per_hour_ex=_per_hour_ex(profit, e, 3), stale=is_stale(e),
                              is_gamble=True))

    # 4) Soul Core reroll: 3 same -> 1 random different basic Soul Core (EV)
    cores = [it for it in items if it.category == "SoulCores" and it.name.startswith("Soul Core of")]
    if len(cores) >= 4:
        for c in cores:
            others = [o.exalt_value for o in cores if o is not c]
            ev = statistics.median(others)
            profit = ev - 3 * c.exalt_value
            flips.append(Flip("Soul Core reroll (gamble)", "Reforging Bench 3 → 1 random",
                              f"3× {c.name}", f"Random Soul Core (median {ev:.1f} Ex)",
                              3 * c.exalt_value, ev, liq(c), "Low - median gamble, not expected value",
                              volume_divine=c.volume_divine,
                              per_hour_ex=_per_hour_ex(profit, c, 3), stale=is_stale(c),
                              is_gamble=True))

    for f in flips:
        if f.est_gold_fee == 0:
            m = re.match(r"^(\d+)×", f.inputs)
            qty = int(m.group(1)) if m else 1
            f.est_gold_fee = _estimate_gold_fee(qty, f.cost_ex, f.kind)
        # __post_init__ ran before cost/revenue were known in some paths;
        # recompute the explicit fields from the final numbers.
        f.spread_pct = f.roi_pct
        f.buy_ex = f.cost_ex
        f.sell_ex = f.revenue_ex
        if f.roi_pct > SUSPICIOUS_ROI:
            f.confidence = "Suspicious - verify recipe in-game"
        if f.stale:
            f.confidence = "Stale price — verify in-game"
    good = [f for f in flips
            if f.profit_ex >= min_profit_ex and f.roi_pct >= min_roi
            and f.liquidity >= min_liquidity and f.volume_divine >= min_volume_divine]
    good.sort(key=lambda f: f.rank_score, reverse=True)
    return good


# ===================================================================== alerts
@dataclass
class Alert:
    watch_id: int
    title: str
    message: str


def check_watchlist(db: MarketDatabase, league: str, by_id: dict[str, MarketItem]) -> list[Alert]:
    alerts: list[Alert] = []
    now = time.time()
    for w in db.get_watchlist(league):
        if not w.enabled:
            continue
        it = by_id.get(w.item_id)
        if not it:
            continue
        if w.kind == "change":
            # 24h change from poe.ninja's sparkline: the points are
            # cumulative % changes against 7 days ago, so the last day's
            # move is the ratio of the last two points — the last point
            # alone is the 7-day move, not a 24h move. No two points,
            # no verdict.
            if w.pct is None:
                continue
            change_24h = change_24h_for(it.sparkline)
            if change_24h is None:
                continue
            hit = (w.direction == "above" and change_24h >= w.pct) or (
                w.direction == "below" and change_24h <= -w.pct
            )
            if not hit or (w.last_triggered_at and now - w.last_triggered_at < ALERT_COOLDOWN):
                continue
            db.mark_watch_triggered(w.watch_id)
            db.record_alert(league, w.item_id, it.name, w.direction, w.threshold_ex, it.exalt_value,
                            kind="change", pct=w.pct)
            verb = "rose" if w.direction == "above" else "fell"
            alerts.append(Alert(w.watch_id, f"PoE 2 price alert: {it.name}",
                                f"{it.name} {verb} {change_24h:+.1f}% in 24h (alert at {w.pct:g}%)"))
            continue
        hit = (w.direction == "above" and it.exalt_value >= w.threshold_ex) or (
            w.direction == "below" and it.exalt_value <= w.threshold_ex
        )
        if not hit or (w.last_triggered_at and now - w.last_triggered_at < ALERT_COOLDOWN):
            continue
        db.mark_watch_triggered(w.watch_id)
        db.record_alert(league, w.item_id, it.name, w.direction, w.threshold_ex, it.exalt_value)
        verb = "rose above" if w.direction == "above" else "dropped below"
        alerts.append(Alert(w.watch_id, f"PoE 2 price alert: {it.name}",
                            f"{it.name} {verb} {w.threshold_ex:g} Ex - now {it.exalt_value:.2f} Ex"))
    return alerts
