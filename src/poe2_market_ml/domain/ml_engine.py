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


# Fixed category order for the one-hot block below. It must not depend
# on which categories happen to be present in one training run, or the
# feature columns would shift meaning between runs. An item whose
# category is not listed (a future poe.ninja category) gets all zeros.
CATEGORY_FEATURES = tuple(EXCHANGE_CATEGORIES)


def _feature_matrix(windows: np.ndarray, item: MarketItem) -> np.ndarray:
    """Vectorised features for many rolling windows of one item. ``windows`` has shape (n, WINDOW)."""
    w = np.clip(np.asarray(windows, dtype=float), -TARGET_CLIP, TARGET_CLIP)
    n = w.shape[0]
    category = np.zeros((n, len(CATEGORY_FEATURES)))
    if item.category in CATEGORY_FEATURES:
        category[:, CATEGORY_FEATURES.index(item.category)] = 1.0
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
        category,                                                  # item category (one-hot)
    ])


def _features(window: list[float], item: MarketItem) -> list[float]:
    return _feature_matrix(np.asarray(window, dtype=float).reshape(1, -1), item)[0].tolist()


class PriceForecaster:
    def __init__(self) -> None:
        self.model: HistGradientBoostingRegressor | None = None
        self.report = ModelReport()
        self.forecasts: dict[str, float] = {}   # item_id -> next-day return (fraction)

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

    def train(self, items: list[MarketItem], local_closes: dict[str, list[float]] | None = None) -> ModelReport:
        started = time.monotonic()
        local_closes = local_closes or {}
        self.report = ModelReport()
        self.forecasts = {}
        series = self._series(items, local_closes)
        by_id = {it.item_id: it for it in items}
        log.info("train: series built in %.1fs: %d items, %d with local history",
                 time.monotonic() - started, len(series), self.report.local_history_items)

        # Build every sample once (vectorised per item), tagged with its age (0 = most recent day of that series)
        X_parts, y_parts, w_parts, age_parts = [], [], [], []
        for iid, rets in series.items():
            n = len(rets)
            if n <= WINDOW:
                continue
            it = by_id[iid]
            arr = np.asarray(rets, dtype=float)
            windows = np.lib.stride_tricks.sliding_window_view(arr[:-1], WINDOW)  # rows t-WINDOW..t-1
            X_parts.append(_feature_matrix(windows, it))
            y_parts.append(np.clip(arr[WINDOW:], -TARGET_CLIP, TARGET_CLIP))
            w_parts.append(np.full(n - WINDOW, 0.3 + math.log1p(max(0.0, it.volume_divine))))  # trust liquid markets more
            age_parts.append(np.arange(n - 1 - WINDOW, -1, -1))
        y = np.concatenate(y_parts) if y_parts else np.empty(0)
        self.report.samples = len(y)
        log.info("train: %d samples built in %.1fs", len(y), time.monotonic() - started)
        if len(y) < MIN_TRAIN_SAMPLES + 30:
            self.report.note = f"Not enough history ({len(y)} samples) - forecasts disabled"
            log.info("train: not enough history (%d samples) - forecasts disabled", len(y))
            return self.report
        X_a, y_a = np.vstack(X_parts), y
        w_a, age_a = np.concatenate(w_parts), np.concatenate(age_parts)

        # ---- walk-forward validation: fold k tests on age == k, trains only on age > k
        fold_preds: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
        for k in range(MAX_FOLDS):
            tr, te = age_a > k, age_a == k
            if tr.sum() < MIN_TRAIN_SAMPLES or te.sum() < 30:
                log.info("train: fold %d skipped (train=%d test=%d)", k, int(tr.sum()), int(te.sum()))
                break
            t_fold = time.monotonic()
            log.info("train: fold %d fitting on %d samples", k, int(tr.sum()))
            m = self._new_model()
            m.fit(X_a[tr], y_a[tr], sample_weight=w_a[tr])
            log.info("train: fold %d fit finished in %.1fs (test=%d)", k, time.monotonic() - t_fold, int(te.sum()))
            fold_preds.append((m.predict(X_a[te]), y_a[te], w_a[te]))
        if not fold_preds:
            self.report.note = f"Not enough history ({len(y)} samples) - forecasts disabled"
            log.info("train: no walk-forward folds - forecasts disabled")
            return self.report

        def gains(shrink: float) -> list[float]:
            out = []
            for p, yt, wt in fold_preds:
                naive = np.average(np.abs(yt), weights=wt)
                model = np.average(np.abs(p * shrink - yt), weights=wt)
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
            (round(float(np.average(np.abs(p * best - yt), weights=wt)), 4),
             round(float(np.average(np.abs(yt), weights=wt)), 4))
            for p, yt, wt in fold_preds
        ]
        # Empirical interval from the same walk-forward residuals the
        # gate just judged: where actual returns landed relative to the
        # (shrunk) predictions on unseen days. Percentiles, not a
        # normal approximation — daily returns are fat-tailed.
        residuals = np.concatenate([yt - p * best for p, yt, _wt in fold_preds])
        self.report.residual_p10 = round(float(np.percentile(residuals, 10)), 4)
        self.report.residual_p90 = round(float(np.percentile(residuals, 90)), 4)
        self.report.confidence = (
            "Moderate" if self.report.local_history_items >= 5 and self.report.distinct_days >= 14
            else "Limited"
        )
        p0, y0, w0 = fold_preds[0]
        self.report.holdout = len(y0)
        self.report.mae_naive = float(np.average(np.abs(y0), weights=w0))
        self.report.mae_model = float(np.average(np.abs(p0 * best - y0), weights=w0))
        moved = np.abs(y0) > 0.02
        if moved.any():
            self.report.direction_acc = float(np.mean(np.sign(p0[moved]) == np.sign(y0[moved])))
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
            feats = np.vstack([_feature_matrix(np.asarray(series[i][-WINDOW:]).reshape(1, -1), by_id[i]) for i in ids])
            preds = np.clip(self.model.predict(feats) * best, -0.35, 0.35)
            self.forecasts = {i: float(p) for i, p in zip(ids, preds)}

        folds_txt = " / ".join(f"{x:+.1f}%" for x in g)
        if self.report.useful:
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
    useful = forecaster.report.useful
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
        fc = forecaster.forecast_pct(it.item_id) if useful else 0.0
        trend_mult = 1.0 + (max(-0.2, min(0.2, fc / 25.0)) if useful else 0.0)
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
                action=action_label(fc, liq, useful),
                where=where_to_get(it, act_label, player_level),
                farm_line=farm_explanation(it, act_label, player_level, liq, score),
                # Keep note is computed after the score, from the curated
                # list plus the stash Keep ids — it never feeds the score.
                keep_note=keep_note(it, stash_keep_qty=keep_by_item[it.item_id]) if it.item_id in keep_by_item else (keep_note(it) or ""),
            )
        )
    out.sort(key=lambda r: r.score, reverse=True)
    return out
