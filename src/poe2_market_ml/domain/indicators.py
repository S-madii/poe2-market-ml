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
