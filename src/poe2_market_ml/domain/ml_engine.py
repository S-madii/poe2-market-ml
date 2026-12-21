"""
Price-forecast model + stage-aware ranking.

Forecast target: next-day price return (in Divine terms, like poe.ninja).
Training data:
  * poe.ninja 7-day sparklines (cumulative % vs day 0) -> 6 daily returns per item
  * local daily closes from our own hourly snapshots once an item has >= 8 days of history
Every training run is validated walk-forward on the most recent days (each fold trains only on
older data) and compared against the naive "price stays flat" baseline. Predictions are shrunk
towards zero by the factor that validated best. Forecasts only influence rankings when the model
beats the baseline on average AND never loses badly on any fold; otherwise they are info only.

0.7.7 — market shocks. The model learns from price history only, so it
cannot foresee a patch, a balance change, or a build going viral. Two
things keep it honest about that:
  * Market-wide shock detection: each training run measures how much the
    whole liquid market moved on the latest day (and on each walk-forward
    test day). A day where the median liquid item moved a lot and most
    liquid items moved a lot is a shock day — the market repriced, the
    model did not see it coming, and its forecasts are marked unreliable
    for the next day instead of being used for ranking. Shock days are
    also left out of the walk-forward gate: the gate asks whether the
    model beats flat on ordinary days, and a shock day tests luck, not
    skill. Detection only, never prediction — a shock is flagged after
    it happened.
  * Per-item volume spike: today's traded volume divided by the item's
    own median daily volume is a model feature, and an item whose volume
    spiked gets its forecast shrunk further — a spike means the market
    is reacting to something, so the recent price is less trustworthy.
A third, separate watch (data/patchnotes.py) flags items named in GGG's
patch notes before a patch lands; those items' forecasts are unreliable
until the flag expires. See that module for its limits.
"""
from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, field

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor

from poe2_market_ml.config import ML_MAX_LOCAL_DAYS
from poe2_market_ml.data.fetcher import EXCHANGE_CATEGORIES, MarketItem
from poe2_market_ml.domain.act_mapper import evaluate_for_stage, farm_explanation, where_to_get
from poe2_market_ml.domain.keep import keep_note

log = logging.getLogger("poe2_market_ml.ml_engine")

WINDOW = 3                 # past daily returns used as features
TARGET_CLIP = 0.6          # winsorise daily returns at +/-60 %
MIN_TRAIN_SAMPLES = 200
MAX_FOLDS = 3              # walk-forward folds (most recent days)
SHRINKS = (0.25, 0.5, 0.75, 1.0)
USEFUL_MEAN_GAIN = 3.0     # % average improvement over flat required
USEFUL_WORST_FOLD = -1.0   # % no fold may be worse than this

# 0.7.7 — market-wide shock detection. A day is a shock day when the
# liquid market moved together: the median liquid item's absolute daily
# move is over SHOCK_MEDIAN_MOVE and more than SHOCK_BIG_SHARE of
# liquid items moved more than SHOCK_BIG_MOVE. Calibrated on the
# league's first week (Dec 2026), where ordinary days already showed a
# median move of ~15% and ~30% of liquid items moving over 25% — so
# the thresholds sit at roughly double the ordinary level, and a shock
# day has to clear both. "Liquid" is volume_divine >= 1 Divine/day:
# a thin item jumping 50% on one trade is noise, not a market shock.
# At least SHOCK_MIN_LIQUID liquid items must be measured, or a tiny
# sample cannot declare a shock.
SHOCK_MEDIAN_MOVE = 0.30
SHOCK_BIG_MOVE = 0.25
SHOCK_BIG_SHARE = 0.45
SHOCK_MIN_LIQUID = 20
SHOCK_LIQUID_MIN_VOLUME = 1.0

# 0.7.7 — per-item volume spike. Today's 24h volume divided by the
# item's own median daily volume over the last SPIKE_WINDOW_DAYS days.
# A ratio at or above SPIKE_THRESHOLD means the market is reacting to
# something, so the item's forecast is shrunk by SPIKE_SHRINK on top
# of the validated shrink — the recent price is less trustworthy when
# volume explodes. The ratio is also a model feature (log scale), so
# the model can learn what spikes usually mean.
SPIKE_WINDOW_DAYS = 7
SPIKE_THRESHOLD = 2.0
SPIKE_SHRINK = 0.5


@dataclass
class ModelReport:
    trained: bool = False
    useful: bool = False
    samples: int = 0
    holdout: int = 0
    mae_model: float = 0.0
    mae_naive: float = 0.0
    direction_acc: float = 0.0
    local_history_items: int = 0
    fold_gains: list = field(default_factory=list)   # % improvement per fold, newest first
    shrink: float = 1.0
    note: str = "Not trained yet"
    # New in 0.3.0 — data-quality signals, so a forecast is never presented
    # as more trustworthy than the history behind it.
    distinct_days: int = 0  # longest local daily-close series (0 = sparklines only)
    fold_maes: list = field(default_factory=list)  # (model MAE, naive MAE) per fold
    confidence: str = "Low"  # Low | Limited | Moderate
    # Empirical 80% interval offsets from walk-forward residuals
    # (10th/90th percentile of actual - predicted, as fractions). A point
    # forecast without its recent miss size reads as more certain than
    # it is; these let callers show the range recent misses imply.
    # Both 0.0 = not measured yet (untrained / not enough history).
    residual_p10: float = 0.0
    residual_p90: float = 0.0
    # 0.7.7 — market shock on the latest day (see module docstring).
    # shock_day: the latest day was a shock day, so forecasts for
    # tomorrow are unreliable and must not drive rankings or sell order.
    # shock_score: median absolute daily move across liquid items that
    # day (fraction). shock_share: share of liquid items that moved
    # more than SHOCK_BIG_MOVE that day. shock_folds_skipped: how many
    # walk-forward test days were shock days and left out of the gate.
    shock_day: bool = False
    shock_score: float = 0.0
    shock_share: float = 0.0
    shock_folds_skipped: int = 0

    @property
    def forecasts_active(self) -> bool:
        """True when forecasts may drive rankings: the model beat flat
        AND the latest day was not a market shock."""
        return self.useful and not self.shock_day

    @property
    def confidence_note(self) -> str:
        if self.local_history_items == 0:
            return "Limited — trained on poe.ninja 7-day sparklines only, no local history yet"
        if self.distinct_days < 14:
            return f"Limited — only {self.distinct_days} days of local history"
        return f"Moderate — {self.local_history_items} items with {self.distinct_days} days of local history"

    @property
    def improvement_pct(self) -> float:
        if self.fold_gains:
            return float(np.mean(self.fold_gains))
        if self.mae_naive <= 0:
            return 0.0
        return (1.0 - self.mae_model / self.mae_naive) * 100.0

    @property
    def worst_fold_pct(self) -> float:
        return float(min(self.fold_gains)) if self.fold_gains else 0.0


@dataclass
class Recommendation:
    item: MarketItem
    forecast_pct: float
    liquidity: float
    accessibility: float
    score: float
    units_for_goal: float
    source_hint: str
    action: str
    extra: dict = field(default_factory=dict)
    # 0.4.0: where it drops in *this* act, and one line explaining the
    # ranking (value x liquidity x drop realism) — the Advisor shows both,
    # so a rank is never just a number with no reason behind it.
    where: str = ""
    farm_line: str = ""
    # 0.5.2: keep advice — a plain-language note when an item is worth
    # keeping (curated core currency / crafting staples, or marked Keep
    # in the stash). Advice only: it never changes score, order, or
    # the sell plan.
    keep_note: str = ""


def sparkline_returns(spark: list[float]) -> list[float]:
    """poe.ninja sparkline = cumulative % change vs first day -> daily simple returns."""
    if len(spark) < 2:
        return []
    prices = [1.0 + s / 100.0 for s in spark]
    out = []
    for a, b in zip(prices[:-1], prices[1:]):
        if a <= 0.01:
            out.append(0.0)
        else:
            out.append(b / a - 1.0)
    return out


def closes_returns(closes: list[float]) -> list[float]:
    return [(b / a - 1.0) if a > 0 else 0.0 for a, b in zip(closes[:-1], closes[1:])]


def volume_spike_ratio(today_volume: float, recent_volumes: list[float]) -> float:
    """Today's 24h volume / the item's median daily volume over the recent window.

    1.0 = trading at its usual level. No recent volumes, or a median of
    zero, means no baseline to compare against, so 1.0 (no spike).
    """
    recent = [float(v) for v in recent_volumes if v is not None and float(v) > 0]
    if today_volume <= 0 or not recent:
        return 1.0
    baseline = float(np.median(recent))
    return float(today_volume) / baseline if baseline > 0 else 1.0


def _spike_shrink(ratio: float) -> float:
    """Extra forecast shrink for a spiked item (0.7.7): half the forecast
    when today's volume is at least SPIKE_THRESHOLD times its usual
    level. Applied on top of the validated shrink, in training folds
    and in the final forecast alike, so the gate measures what ships."""
    return SPIKE_SHRINK if ratio >= SPIKE_THRESHOLD else 1.0


def spike_ratios(volumes: list[float]) -> list[float]:
    """Volume-spike ratio for every training sample of one item.

    ``volumes`` is aligned with the item's daily closes (oldest ->
    newest). The returned list has one entry per sample, in the same
    order train() builds them: entry k predicts the return on day
    WINDOW + k + 1, and its ratio compares that day's volume with the
    median of the SPIKE_WINDOW_DAYS days before it. Items with no daily
    volumes get 1.0 (no spike) for every sample.
    """
    n = len(volumes)
    n_samples = n - 1 - WINDOW
    if n_samples <= 0:
        return []
    out = []
    for k in range(n_samples):
        t = WINDOW + k  # index into the returns array
        day = t + 1     # index into closes/volumes for that return's day
        out.append(volume_spike_ratio(
            volumes[day], volumes[max(0, day - SPIKE_WINDOW_DAYS):day]))
    return out


def detect_market_shock(series: dict[str, list[float]], by_id: dict[str, MarketItem],
                        age: int = 0) -> tuple[float, float, int, bool]:
    """How much the liquid market moved on one day, ``age`` days ago.

    Returns (median absolute daily move, share of liquid items that
    moved more than SHOCK_BIG_MOVE, number of liquid items measured,
    is_shock). Only items with volume_divine >= SHOCK_LIQUID_MIN_VOLUME
    count: thin items jump on single trades and would cry shock every
    day. A day is a shock when the median liquid move clears
    SHOCK_MEDIAN_MOVE AND the big-move share clears SHOCK_BIG_SHARE —
    both, so one wild item or a merely choppy day cannot trigger it.
    Fewer than SHOCK_MIN_LIQUID liquid items measured means no shock
    can be declared. This detects a shock after it happened; it never
    predicts one coming.
    """
    moves = []
    for iid, rets in series.items():
        if len(rets) <= age:
            continue
        it = by_id.get(iid)
        if it is None or it.volume_divine < SHOCK_LIQUID_MIN_VOLUME:
            continue
        moves.append(abs(rets[-1 - age]))
    n = len(moves)
    if n < SHOCK_MIN_LIQUID:
        return 0.0, 0.0, n, False
    median_move = float(np.median(moves))
    big_share = float(np.mean([m > SHOCK_BIG_MOVE for m in moves]))
    is_shock = median_move > SHOCK_MEDIAN_MOVE and big_share > SHOCK_BIG_SHARE
    return median_move, big_share, n, is_shock


# Fixed category order for the one-hot block below. It must not depend
# on which categories happen to be present in one training run, or the
# feature columns would shift meaning between runs. An item whose
# category is not listed (a future poe.ninja category) gets all zeros.
CATEGORY_FEATURES = tuple(EXCHANGE_CATEGORIES)


def _feature_matrix(windows: np.ndarray, item: MarketItem,
                    spike_log: np.ndarray | None = None) -> np.ndarray:
    """Vectorised features for many rolling windows of one item. ``windows`` has shape (n, WINDOW).

    ``spike_log`` (0.7.7) is one log volume-spike ratio per row, in the
    same order as the windows; None means no volume history (0.0, the
    item trading at its usual level).
    """
    w = np.clip(np.asarray(windows, dtype=float), -TARGET_CLIP, TARGET_CLIP)
    n = w.shape[0]
    category = np.zeros((n, len(CATEGORY_FEATURES)))
    if item.category in CATEGORY_FEATURES:
        category[:, CATEGORY_FEATURES.index(item.category)] = 1.0
    if spike_log is None:
        spike_log = np.zeros(n)
    else:
        spike_log = np.clip(np.asarray(spike_log, dtype=float), math.log(0.1), math.log(10.0))
    return np.column_stack([
        w,                                                         # last WINDOW returns (oldest -> newest)
        w.mean(axis=1),
        w.std(axis=1),
        np.sign(w).sum(axis=1),                                    # streak direction
        w.sum(axis=1),                                             # momentum over the window
        w[:, -1] - w.mean(axis=1),                                 # latest move vs window mean (reversion)
        w.max(axis=1) - w.min(axis=1),                             # range / realised volatility
        np.minimum(w, 0.0).mean(axis=1),                           # downside moves only
        np.full(n, math.log1p(max(0.0, item.volume_divine))),      # liquidity
        np.full(n, math.log10(max(1e-6, item.exalt_value))),       # price level
        spike_log,                                                 # 0.7.7: log volume-spike ratio
        category,                                                  # item category (one-hot)
    ])


def _features(window: list[float], item: MarketItem, spike_log: float = 0.0) -> list[float]:
    return _feature_matrix(np.asarray(window, dtype=float).reshape(1, -1), item,
                           np.asarray([spike_log]))[0].tolist()


class PriceForecaster:
    def __init__(self) -> None:
        self.model: HistGradientBoostingRegressor | None = None
        self.report = ModelReport()
        self.forecasts: dict[str, float] = {}   # item_id -> next-day return (fraction)
        self.volume_spike: dict[str, float] = {}  # item_id -> today's volume / median daily volume
        # 0.7.7: items named in GGG's patch notes (data/patchnotes.py).
        # Their forecasts are unreliable until the flag expires. The
        # MainWindow sets these after training, from the watch state;
        # train() never touches them.
        self.patch_flagged: set[str] = set()
        self.patch_flag_source: str = ""
        self.patch_flagged_until: float = 0.0

    def is_patch_flagged(self, item_id: str, now: float | None = None) -> bool:
        """True when the item is named in the latest patch notes and the
        flag has not expired yet."""
        if item_id not in self.patch_flagged:
            return False
        return (now if now is not None else time.time()) < self.patch_flagged_until

    def _series(self, items: list[MarketItem], local_closes: dict[str, list[float]]) -> dict[str, list[float]]:
        series: dict[str, list[float]] = {}
        local_used = 0
        for it in items:
            closes = local_closes.get(it.item_id, [])
            if len(closes) >= 8:
                # Bound the work: only the most recent ML_MAX_LOCAL_DAYS days
                # can influence tomorrow, however long the local DB is.
                closes = closes[-ML_MAX_LOCAL_DAYS:]
                series[it.item_id] = closes_returns(closes)
                local_used += 1
            else:
                series[it.item_id] = sparkline_returns(it.sparkline)
        self.report.local_history_items = local_used
        return series

    @staticmethod
    def _new_model() -> HistGradientBoostingRegressor:
        return HistGradientBoostingRegressor(
            loss="absolute_error", max_iter=150, max_depth=3, learning_rate=0.05,
            min_samples_leaf=25, l2_regularization=1.0, random_state=7,
        )

    def train(self, items: list[MarketItem], local_closes: dict[str, list[float]] | None = None,
              local_volumes: dict[str, list[float]] | None = None) -> ModelReport:
        started = time.monotonic()
        local_closes = local_closes or {}
        local_volumes = local_volumes or {}
        self.report = ModelReport()
        self.forecasts = {}
        self.volume_spike = {}
        series = self._series(items, local_closes)
        by_id = {it.item_id: it for it in items}
        # 0.7.7: daily volumes aligned with the closes _series() used
        # (same truncation to ML_MAX_LOCAL_DAYS). Only for items with
        # local history; sparkline items have no daily volumes, so
        # their spike ratio stays 1.0 (no spike).
        vol_series: dict[str, list[float]] = {}
        for iid in series:
            closes = local_closes.get(iid, [])
            vols = local_volumes.get(iid, [])
            if len(closes) >= 8 and len(vols) == len(closes):
                vol_series[iid] = vols[-ML_MAX_LOCAL_DAYS:]
            else:
                vol_series[iid] = []
        log.info("train: series built in %.1fs: %d items, %d with local history",
                 time.monotonic() - started, len(series), self.report.local_history_items)

        # Build every sample once (vectorised per item), tagged with its age (0 = most recent day of that series)
        X_parts, y_parts, w_parts, age_parts, spike_parts = [], [], [], [], []
        for iid, rets in series.items():
            n = len(rets)
            if n <= WINDOW:
                continue
            it = by_id[iid]
            arr = np.asarray(rets, dtype=float)
            windows = np.lib.stride_tricks.sliding_window_view(arr[:-1], WINDOW)  # rows t-WINDOW..t-1
            ratios = spike_ratios(vol_series.get(iid, []))
            spike_log = np.log(np.clip(np.asarray(ratios, dtype=float), 0.1, 10.0)) if ratios else None
            X_parts.append(_feature_matrix(windows, it, spike_log))
            y_parts.append(np.clip(arr[WINDOW:], -TARGET_CLIP, TARGET_CLIP))
            w_parts.append(np.full(n - WINDOW, 0.3 + math.log1p(max(0.0, it.volume_divine))))  # trust liquid markets more
            age_parts.append(np.arange(n - 1 - WINDOW, -1, -1))
            spike_parts.append(np.asarray([_spike_shrink(r) for r in ratios], dtype=float)
                               if ratios else np.ones(n - WINDOW))
        y = np.concatenate(y_parts) if y_parts else np.empty(0)
        self.report.samples = len(y)
        log.info("train: %d samples built in %.1fs", len(y), time.monotonic() - started)
        if len(y) < MIN_TRAIN_SAMPLES + 30:
            self.report.note = f"Not enough history ({len(y)} samples) - forecasts disabled"
            log.info("train: not enough history (%d samples) - forecasts disabled", len(y))
            return self.report
        X_a, y_a = np.vstack(X_parts), y
        w_a, age_a = np.concatenate(w_parts), np.concatenate(age_parts)
        spike_a = np.concatenate(spike_parts)

        # ---- 0.7.7: measure shock days first, then leave them out of
        # the gate. The gate asks whether the model beats flat on
        # ordinary days; a shock day is a day the whole market repriced
        # for reasons no price history could foresee, so counting it
        # would test luck, not skill. The exclusion stays visible:
        # fold_gains holds only ordinary test days, and
        # shock_folds_skipped says how many were left out.
        shock_by_age: dict[int, tuple[float, float, int, bool]] = {}
        for k in range(MAX_FOLDS):
            shock_by_age[k] = detect_market_shock(series, by_id, age=k)
        median0, share0, _n0, is_shock0 = shock_by_age[0]
        self.report.shock_day = is_shock0
        self.report.shock_score = round(median0, 4)
        self.report.shock_share = round(share0, 4)

        # ---- walk-forward validation: fold k tests on age == k, trains only on age > k
        fold_preds: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = []
        skipped = 0
        for k in range(MAX_FOLDS):
            if shock_by_age[k][3]:
                skipped += 1
                log.info("train: fold %d skipped — shock day (median liquid move %.0f%%, %.0f%% of liquid items moved >%.0f%%)",
                         k, shock_by_age[k][0] * 100, shock_by_age[k][1] * 100, SHOCK_BIG_MOVE * 100)
                continue
            tr, te = age_a > k, age_a == k
            if tr.sum() < MIN_TRAIN_SAMPLES or te.sum() < 30:
                log.info("train: fold %d skipped (train=%d test=%d)", k, int(tr.sum()), int(te.sum()))
                break
            t_fold = time.monotonic()
            log.info("train: fold %d fitting on %d samples", k, int(tr.sum()))
            m = self._new_model()
            m.fit(X_a[tr], y_a[tr], sample_weight=w_a[tr])
            log.info("train: fold %d fit finished in %.1fs (test=%d)", k, time.monotonic() - t_fold, int(te.sum()))
            fold_preds.append((m.predict(X_a[te]), y_a[te], w_a[te], spike_a[te]))
        self.report.shock_folds_skipped = skipped
        if not fold_preds:
            if skipped:
                self.report.note = ("Latest day(s) were market shocks — validation skipped those days, "
                                    "forecasts stay info only")
            else:
                self.report.note = f"Not enough history ({len(y)} samples) - forecasts disabled"
            log.info("train: no walk-forward folds - forecasts disabled")
            return self.report

        def gains(shrink: float) -> list[float]:
            out = []
            for p, yt, wt, sp in fold_preds:
                naive = np.average(np.abs(yt), weights=wt)
                model = np.average(np.abs(p * shrink * sp - yt), weights=wt)
                out.append((1.0 - model / naive) * 100.0 if naive > 0 else 0.0)
            return out

        self.report.distinct_days = max((len(v) for v in local_closes.values()), default=0)

        # choose the shrink with the best worst-case fold (conservative), tie-break on mean
        gains_by_shrink = {s: gains(s) for s in SHRINKS}
        best = max(SHRINKS, key=lambda s: (round(min(gains_by_shrink[s]), 2), float(np.mean(gains_by_shrink[s]))))
        g = gains_by_shrink[best]
        self.report.shrink = best
        self.report.fold_gains = [round(float(x), 2) for x in g]
        # Per-fold error (with the chosen shrink), so diagnostics show every
        # fold, not just fold 0.
        self.report.fold_maes = [
            (round(float(np.average(np.abs(p * best * sp - yt), weights=wt)), 4),
             round(float(np.average(np.abs(yt), weights=wt)), 4))
            for p, yt, wt, sp in fold_preds
        ]
        # Empirical interval from the same walk-forward residuals the
        # gate just judged: where actual returns landed relative to the
        # (shrunk) predictions on unseen days. Percentiles, not a
        # normal approximation — daily returns are fat-tailed.
        residuals = np.concatenate([yt - p * best * sp for p, yt, _wt, sp in fold_preds])
        self.report.residual_p10 = round(float(np.percentile(residuals, 10)), 4)
        self.report.residual_p90 = round(float(np.percentile(residuals, 90)), 4)
        self.report.confidence = (
            "Moderate" if self.report.local_history_items >= 5 and self.report.distinct_days >= 14
            else "Limited"
        )
        p0, y0, w0, sp0 = fold_preds[0]
        self.report.holdout = len(y0)
        self.report.mae_naive = float(np.average(np.abs(y0), weights=w0))
        self.report.mae_model = float(np.average(np.abs(p0 * best * sp0 - y0), weights=w0))
        moved = np.abs(y0) > 0.02
        if moved.any():
            self.report.direction_acc = float(np.mean(np.sign(p0[moved] * sp0[moved]) == np.sign(y0[moved])))
        self.report.useful = float(np.mean(g)) >= USEFUL_MEAN_GAIN and min(g) >= USEFUL_WORST_FOLD

        # ---- final model on all data, forecast tomorrow
        t_final = time.monotonic()
        log.info("train: final fit on %d samples", len(y_a))
        self.model = self._new_model()
        self.model.fit(X_a, y_a, sample_weight=w_a)
        log.info("train: final fit finished in %.1fs", time.monotonic() - t_final)
        self.report.trained = True
        ids = [iid for iid, rets in series.items() if len(rets) >= WINDOW]
        if ids:
            # 0.7.7: today's volume-spike ratio per item — today's live
            # 24h volume against the median of the recent daily volumes.
            # Sparkline items have no daily volumes, so 1.0 (no spike).
            # A spiked item's forecast is halved on top of the validated
            # shrink, the same rule the walk-forward folds just measured.
            feats, ratios = [], []
            for i in ids:
                vols = vol_series.get(i, [])
                ratio = volume_spike_ratio(
                    by_id[i].volume_divine, vols[-SPIKE_WINDOW_DAYS:] if vols else [])
                ratios.append(ratio)
                self.volume_spike[i] = round(ratio, 2)
                feats.append(_feature_matrix(
                    np.asarray(series[i][-WINDOW:]).reshape(1, -1), by_id[i],
                    np.asarray([math.log(max(0.1, min(10.0, ratio)))]))[0])
            feats = np.vstack(feats)
            preds = np.clip(self.model.predict(feats) * best, -0.35, 0.35)
            preds = preds * np.asarray([_spike_shrink(r) for r in ratios])
            self.forecasts = {i: float(p) for i, p in zip(ids, preds)}

        folds_txt = " / ".join(f"{x:+.1f}%" for x in g)
        if self.report.shock_day:
            self.report.note = (f"Market shock on the latest day (median liquid move "
                                f"{median0 * 100:.0f}%, {share0 * 100:.0f}% of liquid items moved "
                                f"more than {SHOCK_BIG_MOVE * 100:.0f}%) — forecasts are unreliable "
                                "today and do not drive rankings")
        elif self.report.useful:
            self.report.note = f"Beats flat baseline on {len(g)} walk-forward days ({folds_txt})"
        else:
            self.report.note = f"Not reliable yet ({folds_txt} vs flat) - forecast is info only"
        log.info("train: finished in %.1fs: trained=%s useful=%s samples=%d forecasts=%d",
                 time.monotonic() - started, self.report.trained, self.report.useful,
                 self.report.samples, len(self.forecasts))
        return self.report

    def forecast_pct(self, item_id: str) -> float:
        return self.forecasts.get(item_id, 0.0) * 100.0

    def forecast_interval_pct(self, item_id: str) -> tuple[float, float]:
        """80% range (low, high) in % around the point forecast.

        Built from walk-forward residuals, so it reflects how far this
        model actually missed on unseen days, not a theoretical sigma.
        Before training (no residuals measured) it collapses to the
        point forecast itself.
        """
        point = self.forecast_pct(item_id)
        return (point + self.report.residual_p10 * 100.0,
                point + self.report.residual_p90 * 100.0)


def liquidity_score(item: MarketItem, max_log_vol: float) -> float:
    liq = math.log1p(max(0.0, item.volume_divine)) / max(0.1, max_log_vol) * 100.0
    if item.volume_divine < 0.05:
        liq *= 0.3
    return round(liq, 1)


def action_label(forecast_pct: float, liq: float, model_useful: bool) -> str:
    if liq < 12:
        return "ILLIQUID"
    if model_useful and forecast_pct <= -3.0:
        return "SELL NOW"
    if model_useful and forecast_pct >= 3.0:
        return "HOLD"
    if liq >= 45:
        return "FAST SELL"
    return "STEADY"


def goal_in_exalts(target_currency: str, amount: float, rates: dict[str, float]) -> float:
    if target_currency == "Chaos Orb":
        return amount * rates.get("exalts_per_chaos", 12.0)
    if target_currency == "Divine Orb":
        return amount * rates.get("exalts_per_divine", 250.0)
    return amount


def rank_for_stage(
    items: list[MarketItem],
    forecaster: PriceForecaster,
    act_label: str,
    player_level: int,
    target_currency: str,
    target_amount: float,
    rates: dict[str, float],
    category_filter: str = "All",
    search: str = "",
    keep_by_item: dict[str, int] | None = None,
    include_item_id: str | None = None,
) -> list[Recommendation]:
    # 0.5.2: item id -> keep_qty for items the player marked Keep in
    # the stash. Single source of truth is the stash table; this is
    # only the amounts passed in, so the note never duplicates that
    # state elsewhere.
    keep_by_item = keep_by_item or {}
    goal_ex = goal_in_exalts(target_currency, target_amount, rates)
    max_log_vol = max((math.log1p(max(0.0, it.volume_divine)) for it in items), default=1.0)
    active = forecaster.report.forecasts_active
    q = search.strip().lower()
    out: list[Recommendation] = []

    for it in items:
        if category_filter != "All" and it.category != category_filter:
            continue
        if q and q not in it.name.lower():
            continue
        # include_item_id: an item the user explicitly opened (Market
        # Map tile click) always gets a row, even when it cannot drop
        # at their stage yet (farm_weight 0, e.g. Perfect orbs at
        # Lv 55) or is the goal currency (Exalted Orb). Category and
        # search filters above still apply; the caller clears those.
        forced = it.item_id == include_item_id
        if it.item_id == "exalted" and target_currency == "Exalted Orb" and not forced:
            continue
        prof = evaluate_for_stage(it, act_label, player_level)
        if prof.farm_weight <= 0 and not forced:
            continue
        liq = liquidity_score(it, max_log_vol)
        # 0.4.0: the ranking must not depend on a forecast being useful.
        # When the model has not proven itself, fc is shown info-only and
        # trend_mult is exactly 1.0 — value x liquidity x drop realism
        # alone decide the order. (This was already the behaviour; it is
        # now stated, and farm_line makes the three factors visible.)
        # 0.7.7: the same fallback applies on a market-shock day (the
        # whole market repriced, forecasts are unreliable) and for an
        # item named in the latest patch notes (its price is about to
        # be moved by the patch, not by its history).
        flagged = forecaster.is_patch_flagged(it.item_id)
        use_fc = active and not flagged
        fc = forecaster.forecast_pct(it.item_id) if use_fc else 0.0
        trend_mult = 1.0 + (max(-0.2, min(0.2, fc / 25.0)) if use_fc else 0.0)
        value_factor = math.log1p(it.exalt_value) * 18.0 + min(it.exalt_value, 40.0) * 0.6
        score = value_factor * (0.25 + liq / 100.0) * prof.farm_weight * trend_mult
        out.append(
            Recommendation(
                item=it,
                forecast_pct=fc,
                liquidity=liq,
                accessibility=round(prof.farm_weight, 2),
                score=round(score, 2),
                units_for_goal=(goal_ex / it.exalt_value) if it.exalt_value > 0 else float("inf"),
                source_hint=prof.source_hint,
                action=action_label(fc, liq, use_fc),
                where=where_to_get(it, act_label, player_level),
                farm_line=farm_explanation(it, act_label, player_level, liq, score),
                # Keep note is computed after the score, from the curated
                # list plus the stash Keep ids — it never feeds the score.
                keep_note=keep_note(it, stash_keep_qty=keep_by_item[it.item_id]) if it.item_id in keep_by_item else (keep_note(it) or ""),
            )
        )
    out.sort(key=lambda r: r.score, reverse=True)
    return out
