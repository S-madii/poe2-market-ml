"""Background data loading (moved out of main.py in 0.3.0).

All network I/O and ML training run here, on a QThread, so the UI thread
never blocks on poe.ninja or scikit-learn. The worker reports a full
traceback on failure (logged), not just a one-line message.
"""
from __future__ import annotations

import logging
import traceback
from dataclasses import dataclass

from PySide6.QtCore import QThread, Signal

from poe2_market_ml.data.fetcher import MarketData, PoeNinjaFetcher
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


class DataWorker(QThread):
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, league: str, force: bool, cache_only: bool = False) -> None:
        super().__init__()
        self.league, self.force, self.cache_only = league, force, cache_only

    def run(self) -> None:
        try:
            db = MarketDatabase()
            market = PoeNinjaFetcher(db).fetch_all(self.league, force_refresh=self.force, cache_only=self.cache_only)
            if not market.items:
                msg = "No data returned - check league name / internet. " + "; ".join(market.errors[:3])
                log.warning("load failed: %s", msg)
                self.failed.emit(msg)
                return
            fc = PriceForecaster()
            fc.train(market.items, db.get_daily_closes(self.league))
            self.done.emit(LoadResult(market, fc, find_flips(market.items), db.snapshot_stats(self.league),
                                      db.get_last_fetch_time(self.league), self.cache_only))
        except Exception as exc:  # keep the UI alive no matter what
            log.exception("DataWorker failed")
            self.failed.emit(f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=3)}")
