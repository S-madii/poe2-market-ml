"""Central configuration, league validation and logging.

Previously every tunable lived wherever it was first used (fetcher, storage,
ML thresholds, planner constants) and the league was a free-text field that
could silently fetch the wrong league. This module is the single place for
those values, so a future league rotation or threshold change is one edit.
"""
from __future__ import annotations

import logging
import logging.handlers
import os
import re
from pathlib import Path

APP_VERSION = "0.7.3"

KNOWN_LEAGUES = [
    "Conquerors of Wraeclast",
    "Standard",
]
DEFAULT_LEAGUE = "Conquerors of Wraeclast"

_LEAGUE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _'\-]{1,59}$")


def validate_league(league: str) -> str:
    """Return a cleaned league name, or raise ValueError with a plain reason."""
    name = (league or "").strip()
    if not name:
        raise ValueError("League name is empty.")
    if not _LEAGUE_RE.match(name):
        raise ValueError(
            "League names use letters, numbers, spaces, hyphens and apostrophes only."
        )
    return name


def is_known_league(league: str) -> bool:
    return (league or "").strip() in KNOWN_LEAGUES


# --- tunables (single source of truth; modules import these) -------------
CACHE_TTL_SECONDS = 20 * 60
SNAPSHOT_MIN_INTERVAL_SECONDS = 10 * 60
SNAPSHOT_RETENTION_DAYS = 90
ALERT_COOLDOWN_SECONDS = 6 * 3600
MIN_FORCED_REFRESH_INTERVAL_SECONDS = 60
# UI-side watchdog: if a background load has not reported back in this long,
# the UI says so instead of staying on "Loading…" forever. The worker thread
# itself is never killed (unsafe); Retry may start a fresh load once the old
# one is confirmed finished (see MainWindow.load_market).
WORKER_TIMEOUT_SECONDS = 60
# ML training runs in its own worker (0.3.2): the data load must never wait
# for it. If training has not reported back in this long, the UI says so
# and keeps forecasts info-only; the training thread is never killed.
ML_TRAIN_TIMEOUT_SECONDS = 120
# Local daily closes older than this are dropped before training: a very
# long local history cannot make training unbounded, and prices from two
# leagues ago say nothing about tomorrow.
ML_MAX_LOCAL_DAYS = 60
# Local daily closes are only used by the ML model once an item has this
# many days of history (see ml_engine._series); with fewer days the
# closes query buys nothing, so MLWorker skips it entirely.
MIN_LOCAL_HISTORY_DAYS = 8

# Flip Finder thresholds (0.4.0, configurable in Settings; these are the
# defaults). A flip must clear all of them to be shown: enough profit in
# Exalts, enough spread, enough liquidity, and enough daily volume that
# the prices are real and repeatable — not one thin listing.
# Flip Finder thresholds (0.4.0, configurable in Settings; these are the
# defaults). A flip must clear all of them to be shown: enough profit in
# Exalts, enough spread, enough liquidity, and enough daily volume that
# the prices are real and repeatable — not one thin listing.
#
# Defaults are deliberately modest: on live poe.ninja data most recipe
# flips (runes, essences) trade only ~0.01–0.5 Divine/day with liquidity
# scores of 0–5, while the big liquid items score 45–100. A default of
# liquidity 12 / volume 0.5 Divine would hide nearly every flip on a
# normal day and leave the tab permanently empty; 1 / 0.01 keeps the
# genuinely repeatable ones visible, ranks thin ones last, and lets the
# user raise the bar in Settings. (Verified against live data 2026-12-20:
# 11 unfiltered flips, most with liquidity 0–3.)
FLIP_MIN_PROFIT_EX = 0.5
FLIP_MIN_ROI_PCT = 5.0
FLIP_MIN_LIQUIDITY = 1.0
FLIP_MIN_VOLUME_DIVINE = 0.01
# Prices older than this are labelled stale in the Flip Finder and demoted
# in ranking (the app's cache TTL is 20 min; 1h is comfortably stale).
FLIP_STALE_AFTER_SECONDS = 3600


def ml_enabled() -> bool:
    """True unless the user opted out with POE2_ML=off (or 0/false/no).

    Escape hatch for a machine where sklearn training hangs: prices still
    load and the app stays usable, forecasts are just info-only.
    """
    return os.environ.get("POE2_ML", "").strip().lower() not in {"off", "0", "false", "no"}
MAX_ICON_BYTES = 512 * 1024
ICON_CACHE_MAX_BYTES = 200 * 1024 * 1024
ICON_ALLOWED_HOSTS = {"assets.poe.ninja", "web.poecdn.com"}

LOG_DIR_NAME = "logs"
LOG_FILE_NAME = "poe2-market-ml.log"


def setup_logging(log_dir: Path | None = None) -> logging.Logger:
    """Rotating file log + console. Safe to call more than once.

    The log lives in the home cache folder (~/.cache/poe2-market-ml/logs),
    never next to the binary: a root-owned /opt install must start as a
    normal user. Runs the legacy database migration first, so the first
    log line can already say the database was moved.
    """
    from poe2_market_ml.data.storage import LOG_DIR, migrate_legacy_database

    migrate_legacy_database()
    root = Path(log_dir) if log_dir is not None else LOG_DIR
    root.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("poe2_market_ml")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        fh = logging.handlers.RotatingFileHandler(
            root / LOG_FILE_NAME, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logger.addHandler(fh)
        sh = logging.StreamHandler()
        sh.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        logger.addHandler(sh)
    logger.propagate = False
    return logger


def get_logger(name: str = "poe2_market_ml") -> logging.Logger:
    return logging.getLogger(name)
