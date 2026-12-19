"""Background data loading (moved out of main.py in 0.3.0).

All network I/O and ML training run here, on a QThread, so the UI thread
never blocks on poe.ninja or scikit-learn. The worker reports a full
traceback on failure (logged), not just a one-line message.

Stuck-loading fix (0.3.1): every stage is logged with elapsed time, so a
load that never reports back can be located from cache/logs/poe2-market-ml.log
instead of leaving only the "migrated database schema" line. A fresh fetch
that returns 0 items falls back to usable cached data instead of failing
with an empty UI, and the worker never emits nothing: it emits done or
failed on every path through run().
"""
from __future__ import annotations

import logging
import time
import traceback
from dataclasses import dataclass

from PySide6.QtCore import QThread, Signal

from poe2_market_ml.data.fetcher import (
    EXCHANGE_CATEGORIES,
    MarketData,
    PoeNinjaFetcher,
    compute_rates,
    parse_items,
    validate_payload,
)
from poe2_market_ml.data.storage import MarketDatabase
from poe2_market_ml.domain.ml_engine import PriceForecaster
from poe2_market_ml.domain.planner import Flip, find_flips

log = logging.getLogger("poe2_market_ml.worker")


@dataclass
class LoadResult:
    market: MarketData
    forecaster: PriceForecaster
    flips: list[Flip]
    stats: dict
    last_fetch: int | None
    cache_only: bool = False
    seq: int = 0  # load generation, for log correlation (UI ignores stale workers by sender)


def load_cached_market(db: MarketDatabase, league: str) -> MarketData | None:
    """Build a MarketData purely from the SQLite cache — no network.

    Used when a fresh fetch returns 0 items: showing yesterday's cached
    prices with a banner beats an empty UI. Returns None when there is no
    usable cached data. Kept free of Qt so tests can call it directly.
    """
    cached = db.get_cached_many(league, EXCHANGE_CATEGORIES)
    if not cached:
        return None
    raw: dict = {}
    for cat, (_fetched_at, payload) in cached.items():
        valid = validate_payload(cat, payload)
        if valid is not None and valid.get("lines"):
            raw[cat] = valid
    if not raw:
        return None
    rates, rates_from_fallback, rates_live = compute_rates(raw.get("Currency"))
    items, dropped = parse_items(raw, rates)
    if not items:
        return None
    return MarketData(
        items=items,
        rates=rates,
        from_network=False,
        errors=["Fresh fetch returned no items — showing cached prices."],
        rates_from_fallback=rates_from_fallback,
        rates_live=rates_live,
        dropped=dropped,
        category_ages={cat: ts for cat, (ts, _payload) in cached.items()},
    )


class DataWorker(QThread):
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, league: str, force: bool, cache_only: bool = False, seq: int = 0) -> None:
        super().__init__()
        self.league, self.force, self.cache_only = league, force, cache_only
        self.seq = seq

    def run(self) -> None:
        started = time.monotonic()
        log.info("worker #%d started: league=%r force=%s cache_only=%s",
                 self.seq, self.league, self.force, self.cache_only)
        try:
            db = MarketDatabase()
            log.info("worker #%d database ready in %.1fs", self.seq, time.monotonic() - started)
            t_fetch = time.monotonic()
            market = PoeNinjaFetcher(db).fetch_all(self.league, force_refresh=self.force, cache_only=self.cache_only)
            log.info("worker #%d fetch finished in %.1fs: %d items, %d errors, from_network=%s",
                     self.seq, time.monotonic() - t_fetch, len(market.items),
                     len(market.errors), market.from_network)
            if not market.items:
                log.warning("worker #%d fresh fetch returned 0 items (errors=%r) — trying cached data",
                            self.seq, market.errors[:3])
                cached = load_cached_market(db, self.league)
                if cached is not None:
                    log.info("worker #%d using cached fallback: %d items", self.seq, len(cached.items))
                    market = cached
                else:
                    msg = "No data returned - check league name / internet. " + "; ".join(market.errors[:3])
                    log.warning("worker #%d load failed after %.1fs: %s", self.seq, time.monotonic() - started, msg)
                    self.failed.emit(msg)
                    return
            t_train = time.monotonic()
            log.info("worker #%d training model on %d items", self.seq, len(market.items))
            fc = PriceForecaster()
            fc.train(market.items, db.get_daily_closes(self.league))
            log.info("worker #%d train finished in %.1fs: trained=%s useful=%s samples=%d",
                     self.seq, time.monotonic() - t_train, fc.report.trained,
                     fc.report.useful, fc.report.samples)
            result = LoadResult(market, fc, find_flips(market.items), db.snapshot_stats(self.league),
                                db.get_last_fetch_time(self.league), self.cache_only, seq=self.seq)
            log.info("worker #%d emitting done after %.1fs: %d items",
                     self.seq, time.monotonic() - started, len(market.items))
            self.done.emit(result)
        except Exception as exc:  # keep the UI alive no matter what
            log.exception("worker #%d failed after %.1fs", self.seq, time.monotonic() - started)
            self.failed.emit(f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=3)}")
