"""Central configuration, league validation and logging.

Previously every tunable lived wherever it was first used (fetcher, storage,
ML thresholds, planner constants) and the league was a free-text field that
could silently fetch the wrong league. This module is the single place for
those values, so a future league rotation or threshold change is one edit.
"""
from __future__ import annotations

import logging
import logging.handlers
import re
from pathlib import Path

APP_VERSION = "0.3.1"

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
MAX_ICON_BYTES = 512 * 1024
ICON_CACHE_MAX_BYTES = 200 * 1024 * 1024
ICON_ALLOWED_HOSTS = {"assets.poe.ninja", "web.poecdn.com"}

LOG_DIR_NAME = "cache/logs"
LOG_FILE_NAME = "poe2-market-ml.log"


def setup_logging(app_dir: Path | None = None) -> logging.Logger:
    """Rotating file log + console. Safe to call more than once."""
    from poe2_market_ml.data.storage import APP_DIR as _APP_DIR

    root = Path(app_dir) if app_dir is not None else _APP_DIR
    log_dir = root / LOG_DIR_NAME
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("poe2_market_ml")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        fh = logging.handlers.RotatingFileHandler(
            log_dir / LOG_FILE_NAME, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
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
