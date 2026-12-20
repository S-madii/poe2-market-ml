"""Price-chart indicators from the daily history the app already stores.

Everything here is computed from real data only: hourly snapshots
grouped by day, plus backfilled daily closes for days with no snapshot.
Nothing is invented — a day with one close and no earlier close is a
flat candle (open = close), and indicators are not shown at all until
an item has 8 distinct days of history (MIN_LOCAL_HISTORY_DAYS).
"""
from __future__ import annotations

import datetime

MIN_DAYS = 8
MA_PERIOD = 5
BOLLINGER_PERIOD = 5
BOLLINGER_K = 2.0
RSI_PERIOD = 7


def build_daily_ohlc(history: list[tuple[int, float]],
                     daily_closes: dict[str, float] | None = None) -> list[tuple[str, float, float, float, float]]:
    """Daily candles (day, open, high, low, close) in the unit of the inputs.

    history: [(unix_ts, value)] from snapshots — several points per day
    give a real open/high/low/close. daily_closes: {day: value} from
    backfill — one point per day, so the open is the previous day's
    close (or the value itself when there is no earlier day). A live
    snapshot day always wins over a backfilled close for the same day.
    """
    by_day: dict[str, list[float]] = {}
    for ts, value in history:
        day = datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%d")
        by_day.setdefault(day, []).append(float(value))
    candles: dict[str, tuple[float, float, float, float]] = {}
    for day, values in by_day.items():
        candles[day] = (values[0], max(values), min(values), values[-1])
    closes = dict(daily_closes or {})
    for day in sorted(closes):
        if day in candles:
            continue
        value = float(closes[day])
        earlier = [d for d in candles if d < day] + [d for d in closes if d < day]
        prev = None
        if earlier:
            last_day = max(earlier)
            prev = candles[last_day][3] if last_day in candles else float(closes[last_day])
        open_v = prev if prev is not None else value
        candles[day] = (open_v, max(open_v, value), min(open_v, value), value)
    out = []
    for day in sorted(candles):
        o, h, l, c = candles[day]
        out.append((day, o, h, l, c))
    return out


def moving_average(values: list[float], period: int = MA_PERIOD) -> list[tuple[int, float]]:
    """(index, average) for each point once `period` values exist."""
    if period <= 0:
        raise ValueError("period must be positive")
    out = []
    for i in range(period - 1, len(values)):
        window = values[i - period + 1:i + 1]
        out.append((i, sum(window) / len(window)))
    return out


def bollinger(values: list[float], period: int = BOLLINGER_PERIOD,
              k: float = BOLLINGER_K) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    """(upper, lower) bands: moving average +/- k standard deviations."""
    if period <= 0:
        raise ValueError("period must be positive")
    upper, lower = [], []
    for i in range(period - 1, len(values)):
        window = values[i - period + 1:i + 1]
        mean = sum(window) / len(window)
        var = sum((v - mean) ** 2 for v in window) / len(window)
        band = k * (var ** 0.5)
        upper.append((i, mean + band))
        lower.append((i, mean - band))
    return upper, lower


def rsi(values: list[float], period: int = RSI_PERIOD) -> float | None:
    """Wilder's RSI over the last `period` daily changes. None when there
    are fewer than period + 1 values. 100 when there were no down moves,
    0 when there were no up moves."""
    if len(values) < period + 1:
        return None
    gains, losses = [], []
    for prev, cur in zip(values, values[1:]):
        change = cur - prev
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for g, l in zip(gains[period:], losses[period:]):
        avg_gain = (avg_gain * (period - 1) + g) / period
        avg_loss = (avg_loss * (period - 1) + l) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def rsi_label(value: float | None) -> str:
    if value is None:
        return "—"
    if value >= 70:
        return f"{value:.0f} (high — price has risen fast)"
    if value <= 30:
        return f"{value:.0f} (low — price has fallen fast)"
    return f"{value:.0f} (neutral)"


# ------------------------------------------------------- change over a window
# poe.ninja's sparkline points are cumulative % changes against the price
# 7 days ago, so the last point equals totalChange. The change over the
# most recent day is the ratio of the last two points, not the last point
# itself — the last point alone is the 7-day move, not a 24h move.
def change_24h(sparkline: list[float]) -> float | None:
    """% change over the most recent day, or None without two points."""
    if len(sparkline) < 2:
        return None
    prev = 1.0 + sparkline[-2] / 100.0
    if prev <= 0:
        return None
    return ((1.0 + sparkline[-1] / 100.0) / prev - 1.0) * 100.0


def display_change_7d(name: str, total_change_7d: float) -> float:
    """7d % as shown next to a price in Exalts. Exalted Orb is the unit
    those prices are in — 1 Ex is always 1 Ex — so its change is 0.0%,
    not the -66% its Divine-denominated price moved while Divine rose
    against Exalted in launch week."""
    if name == "Exalted Orb":
        return 0.0
    return total_change_7d


# -------------------------------------------------------------- movers filter
# A mover must be genuinely liquid. The old bar (a log-scaled liquidity
# score of 12) passed items trading 4 Divine a day, and in launch week
# the 7d window covers the whole market repricing by hundreds of percent,
# so the 7d movers were thin uniques at +3020% and -95%. Movers therefore
# use the 24h change, a real volume floor in Divine, and a price cap that
# keeps single-listing items out. Fewer than 5 may pass — the list is
# never padded with thin items to reach 5.
MIN_MOVER_VOLUME_DIVINE = 1000.0
MAX_MOVER_EXALT_VALUE = 1000.0
MIN_MOVER_SPARK_POINTS = 7


def liquid_movers(items) -> tuple[list, list, int]:
    """(rising, falling, hidden) by 24h change. Each list holds at most 5
    items, in move order. `hidden` counts the items that failed the
    liquidity bar, so the UI can say how many were left out."""
    from poe2_market_ml.data.fetcher import MarketItem  # local: avoids a cycle

    passing: list[tuple[MarketItem, float]] = []
    for it in items:
        if it.volume_divine < MIN_MOVER_VOLUME_DIVINE:
            continue
        if it.exalt_value > MAX_MOVER_EXALT_VALUE:
            continue
        if len(it.sparkline) < MIN_MOVER_SPARK_POINTS:
            continue
        if it.name == "Exalted Orb":
            continue
        chg = change_24h(it.sparkline)
        if chg is None:
            continue
        passing.append((it, chg))
    rising = [it for it, _ in sorted(passing, key=lambda t: t[1], reverse=True)[:5]]
    falling = [it for it, _ in sorted(passing, key=lambda t: t[1])[:5]]
    return rising, falling, len(items) - len(passing)
