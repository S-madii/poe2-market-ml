"""Background data loading (moved out of main.py in 0.3.0).

All network I/O and ML training run here, on a QThread, so the UI thread
never blocks on poe.ninja or scikit-learn. The worker reports a full
traceback on failure (logged), not just a one-line message.

Stuck-loading fix (0.3.1): every stage is logged with elapsed time, so a
load that never reports back can be located from ~/.cache/poe2-market-ml/logs/poe2-market-ml.log
instead of leaving only the "migrated database schema" line. A fresh fetch
that returns 0 items falls back to usable cached data instead of failing
with an empty UI, and the worker never emits nothing: it emits done or
failed on every path through run().

ML-training split (0.3.2): the user's log stopped at "training model on
612 items" — fetch took 0.0s, training took 40s+ on their machine (vs
~2s here), so the whole load looked stuck. DataWorker now only fetches
and emits done with an *untrained* forecaster, so prices show immediately;
MLWorker trains afterwards on its own thread and reports via a second
signal. A training failure or slowness can never block the data load
again. Training is also bounded: local closes are truncated to 60 days
(see ml_engine), and sklearn is limited to one thread inside the worker
(threadpoolctl), which is the usual suspect for OpenMP stalls inside a
QThread.
"""
from __future__ import annotations

import logging
import time
import traceback
from dataclasses import dataclass

from PySide6.QtCore import QThread, Signal

from poe2_market_ml.data.backfill import backfill_history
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
            # 0.3.2: do NOT train here. Training used to run before done was
            # emitted, so a slow train (40s+ on the user's machine) left the
            # UI on "Loading…" with prices already in hand. Emit now with an
            # untrained forecaster; MLWorker trains afterwards (see below).
            fc = PriceForecaster()
            fc.report.note = "Training model in background…"
            # 0.4.0: flips get the price ages (so stale prices are demoted)
            # and the configured thresholds — the worker reads QSettings
            # defaults here; the UI re-runs find_flips with the live
            # Settings values on refresh (see MainWindow.refresh_flips).
            from poe2_market_ml.config import (
                FLIP_MIN_LIQUIDITY, FLIP_MIN_PROFIT_EX, FLIP_MIN_ROI_PCT, FLIP_MIN_VOLUME_DIVINE,
            )
            flips = find_flips(market.items, min_profit_ex=FLIP_MIN_PROFIT_EX, min_roi=FLIP_MIN_ROI_PCT,
                               min_liquidity=FLIP_MIN_LIQUIDITY, min_volume_divine=FLIP_MIN_VOLUME_DIVINE,
                               category_ages=market.category_ages)
            result = LoadResult(market, fc, flips, db.snapshot_stats(self.league),
                                db.get_last_fetch_time(self.league), self.cache_only, seq=self.seq)
            log.info("worker #%d emitting done after %.1fs: %d items (forecaster untrained — ML trains next)",
                     self.seq, time.monotonic() - started, len(market.items))
            self.done.emit(result)
        except Exception as exc:  # keep the UI alive no matter what
            log.exception("worker #%d failed after %.1fs", self.seq, time.monotonic() - started)
            self.failed.emit(f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=3)}")


class BackfillWorker(QThread):
    """League-launch history backfill on its own thread (0.5.0).

    Manual only — MainWindow starts it from the Settings button. The
    run is sequential and rate-limited inside backfill_history(); a
    failure for one item never fails the run, it is collected in the
    result. Network errors that escape the per-item handling still
    report via failed, never crash the UI.
    """

    done = Signal(object)  # BackfillResult
    failed = Signal(str)

    def __init__(self, league: str, items: list, details_ids: dict, seq: int = 0) -> None:
        super().__init__()
        self.league, self.items, self.details_ids, self.seq = league, list(items), details_ids, seq

    def run(self) -> None:
        started = time.monotonic()
        log.info("backfill #%d started: league=%r items=%d", self.seq, self.league, len(self.items))
        try:
            db = MarketDatabase()
            result = backfill_history(db, self.league, self.items, self.details_ids)
            log.info("backfill #%d finished in %.1fs: %s", self.seq, time.monotonic() - started, result.summary())
            self.done.emit(result)
        except Exception as exc:  # keep the UI alive no matter what
            log.exception("backfill #%d failed after %.1fs", self.seq, time.monotonic() - started)
            self.failed.emit(f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=3)}")


class SnapshotSyncWorker(QThread):
    """Merge the GitHub Actions snapshots branch on its own thread (0.5.1).

    Manual only — MainWindow starts it from the Settings button. The
    merge itself is row-level (see data/sync.py): it never replaces the
    local database file, so a failure here can only leave the local
    data untouched, never lose it.
    """

    done = Signal(object)  # SyncResult | None
    failed = Signal(str)

    def __init__(self, force: bool = False, seq: int = 0) -> None:
        super().__init__()
        self.force, self.seq = force, seq

    def run(self) -> None:
        from poe2_market_ml.data.sync import pull_snapshots

        started = time.monotonic()
        log.info("snapshot sync #%d started (force=%s)", self.seq, self.force)
        try:
            result = pull_snapshots(force=self.force)
            log.info("snapshot sync #%d finished in %.1fs: %s",
                     self.seq, time.monotonic() - started,
                     result.summary() if result else "nothing to merge")
            self.done.emit(result)
        except Exception as exc:  # keep the UI alive no matter what
            log.exception("snapshot sync #%d failed after %.1fs", self.seq, time.monotonic() - started)
            self.failed.emit(f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=3)}")


class UpdateCheckWorker(QThread):
    """Check GitHub for a newer release (0.7.5), on its own thread.

    Runs at startup and at most once a day while the app is open.
    A failure only reports via failed — the app never nags about an
    update it could not check for.
    """

    done = Signal(object)  # ReleaseInfo | None (None = no newer release)
    failed = Signal(str)

    def __init__(self, current_version: str, seq: int = 0) -> None:
        super().__init__()
        self.current_version, self.seq = current_version, seq

    def run(self) -> None:
        from poe2_market_ml.domain.updater import fetch_latest_release, is_newer

        started = time.monotonic()
        log.info("update check #%d started: current=%s", self.seq, self.current_version)
        try:
            release = fetch_latest_release()
            if release is None:
                log.info("update check #%d finished in %.1fs: no release found",
                         self.seq, time.monotonic() - started)
                self.done.emit(None)
                return
            newer = is_newer(release.tag, self.current_version)
            log.info("update check #%d finished in %.1fs: latest=%s newer=%s",
                     self.seq, time.monotonic() - started, release.tag, newer)
            self.done.emit(release if newer else None)
        except Exception as exc:  # a failed check is not a failed app
            log.warning("update check #%d failed after %.1fs: %s",
                        self.seq, time.monotonic() - started, exc)
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class PatchNotesWorker(QThread):
    """Check GGG's patch-notes forum for a new patch-notes post (0.7.7),
    on its own thread.

    Runs at most once an hour while the app is open (the MainWindow
    enforces the interval). A failed check only reports via failed —
    the previous flags stay in place, and the app never nags about a
    page it could not reach. ``done`` carries ``(live state,
    unavailable)``: the state is None when the check found no live
    flag (readable listings hold no post, or the old flag expired),
    and ``unavailable`` is True when no listing could be read at all
    (fetch failed, or the page is a JavaScript shell) — then the
    caller keeps the previous flags and says the watch is unavailable
    instead of claiming no patch notes exist.
    """

    done = Signal(object)  # (PatchNotesState | None, unavailable: bool)
    failed = Signal(str)

    def __init__(self, known_names: dict, previous: object = None, seq: int = 0) -> None:
        super().__init__()
        self.known_names, self.previous, self.seq = known_names, previous, seq

    def run(self) -> None:
        from poe2_market_ml.data.patchnotes import check_patch_notes

        started = time.monotonic()
        log.info("patch-notes check #%d started", self.seq)
        try:
            state, unavailable = check_patch_notes(self.known_names, previous=self.previous)
        except Exception as exc:  # a failed check is not a failed app
            log.warning("patch-notes check #%d failed after %.1fs: %s",
                        self.seq, time.monotonic() - started, exc)
            self.failed.emit(f"{type(exc).__name__}: {exc}")
            return
        log.info("patch-notes check #%d finished in %.1fs: %s",
                 self.seq, time.monotonic() - started,
                 "watch unavailable" if unavailable
                 else "no live flag" if state is None
                 else f"{len(state.flagged_item_ids)} item(s) flagged")
        self.done.emit((state, unavailable))


class UpdateDownloadWorker(QThread):
    """Download a release asset (0.7.5), on its own thread, with
    progress. Verifies the archive opens before reporting done — a
    truncated download must never reach the installer."""

    progress = Signal(int, int)  # done bytes, total bytes
    done = Signal(str)  # path to the downloaded asset
    failed = Signal(str)

    def __init__(self, url: str, dest: str, size: int = 0, seq: int = 0) -> None:
        super().__init__()
        self.url, self.dest, self.size, self.seq = url, dest, size, seq

    def run(self) -> None:
        from pathlib import Path

        from poe2_market_ml.domain.updater import download_asset, verify_archive

        started = time.monotonic()
        log.info("update download #%d started: %s", self.seq, self.url)
        try:
            path = download_asset(self.url, Path(self.dest), size=self.size,
                                  progress_cb=lambda d, t: self.progress.emit(d, t))
            if not verify_archive(path):
                raise IOError("Downloaded file is not a valid archive — it may be truncated")
            log.info("update download #%d finished in %.1fs: %s (%d bytes)",
                     self.seq, time.monotonic() - started, path, path.stat().st_size)
            self.done.emit(str(path))
        except Exception as exc:
            log.warning("update download #%d failed after %.1fs: %s",
                        self.seq, time.monotonic() - started, exc)
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class ScoutWorker(QThread):
    """poe2scout cross-check prices on their own thread (0.6.0).

    Runs after the data load, like MLWorker: poe.ninja prices are
    already shown, and a poe2scout failure only reports via failed —
    it never touches the load result.
    """

    done = Signal(object)  # dict[str, float]: item name -> price in Ex
    failed = Signal(str)

    def __init__(self, league: str, seq: int = 0) -> None:
        super().__init__()
        self.league, self.seq = league, seq

    def run(self) -> None:
        from poe2_market_ml.data.scout import Poe2ScoutClient

        started = time.monotonic()
        log.info("scout #%d started: league=%r", self.seq, self.league)
        try:
            db = MarketDatabase()
            client = Poe2ScoutClient(db)
            # 0.9.0: uniques too, same client, same cache behaviour —
            # the detail panel shows the scout line for uniques the same
            # way it does for currency. fetch_uniques() returns Chaos
            # prices (the default Ex unit clamps cheap uniques to 1);
            # the Chaos Orb price from the currency page is the honest
            # conversion rate, so uniques join the merged dict in Ex.
            # Without a Chaos rate the uniques are dropped, not guessed.
            # Names do not collide between the two categories, so one
            # merged dict is enough.
            prices = client.fetch_currency(self.league)
            uniques_chaos = client.fetch_uniques(self.league)
            chaos_ex = prices.get("Chaos Orb") or 0.0
            uniques = {}
            if uniques_chaos:
                if chaos_ex > 0:
                    uniques = {n: p * chaos_ex for n, p in uniques_chaos.items()}
                else:
                    log.warning("scout #%d: no Chaos Orb price, dropping %d uniques",
                                self.seq, len(uniques_chaos))
            prices.update(uniques)
            log.info("scout #%d finished in %.1fs: %d prices (%d uniques)",
                     self.seq, time.monotonic() - started, len(prices), len(uniques))
            if prices:
                self.done.emit(prices)
            else:
                self.failed.emit("poe2scout returned no prices")
        except Exception as exc:  # keep the UI alive no matter what
            log.exception("scout #%d failed after %.1fs", self.seq, time.monotonic() - started)
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class MLWorker(QThread):
    """Trains the price forecaster on its own thread, after the data load.

    The data load never waits for this: MainWindow shows prices from
    DataWorker.done first, then starts MLWorker. Its trained/failed
    signals only swap in forecasts; if it fails or is slow, the UI stays
    usable with forecasts marked info-only.
    """

    trained = Signal(object)  # PriceForecaster
    failed = Signal(str)

    def __init__(self, league: str, items: list, seq: int = 0) -> None:
        super().__init__()
        self.league, self.items, self.seq = league, list(items), seq

    def run(self) -> None:
        started = time.monotonic()
        log.info("ml #%d started: league=%r items=%d", self.seq, self.league, len(self.items))
        try:
            db = MarketDatabase()
            t_closes = time.monotonic()
            # 0.3.3: daily closes are only usable once an item has >= 8
            # days of local history (ml_engine._series); the user's DB had
            # 1.5 days, so the old code spent 29.9s on a query whose result
            # was thrown away. Check the span first (one cheap aggregate)
            # and skip the query entirely when it cannot help.
            from poe2_market_ml.config import MIN_LOCAL_HISTORY_DAYS
            days = db.snapshot_distinct_days(self.league)
            if days < MIN_LOCAL_HISTORY_DAYS:
                log.info("ml #%d skipping daily closes: only %d distinct day(s) (< %d) — "
                         "local history is unused, training on sparklines only",
                         self.seq, days, MIN_LOCAL_HISTORY_DAYS)
                closes = {}
                volumes = {}
            else:
                log.info("ml #%d fetching daily closes (%d distinct days)", self.seq, days)
                closes = db.get_daily_closes(self.league)
                # 0.7.7: daily volumes, aligned with the closes above,
                # for the volume-spike feature.
                volumes = db.get_daily_volumes(self.league)
            log.info("ml #%d daily closes finished in %.1fs: %d items, %d points",
                     self.seq, time.monotonic() - t_closes, len(closes),
                     sum(len(v) for v in closes.values()))
            fc = PriceForecaster()
            log.info("ml #%d training model on %d items", self.seq, len(self.items))
            try:
                # sklearn's OpenMP pool is a prime suspect for stalls inside
                # a QThread; one thread is plenty for 150-iteration HGB fits
                # and removes that failure mode entirely.
                from threadpoolctl import threadpool_limits
                with threadpool_limits(1):
                    fc.train(self.items, closes, volumes)
            except ImportError:
                log.info("ml #%d threadpoolctl unavailable — training without a thread limit", self.seq)
                fc.train(self.items, closes, volumes)
            log.info("ml #%d train finished in %.1fs: trained=%s useful=%s samples=%d",
                     self.seq, time.monotonic() - started, fc.report.trained,
                     fc.report.useful, fc.report.samples)
            self.trained.emit(fc)
        except Exception as exc:
            log.exception("ml #%d failed after %.1fs", self.seq, time.monotonic() - started)
            self.failed.emit(f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=3)}")
