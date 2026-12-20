"""Safe merge of hourly-collected price history into the local database.

Why this exists (0.5.1): the 0.5.0 docs told the user to pull the
GitHub Actions collector history with
``git checkout origin/data/snapshots -- market_history.db``. That
replaces the whole local database file with the runner's copy, which
was built from scratch and holds only snapshots — the user's stash,
sales ledger, watchlist and settings stored in their local DB would
be wiped. A plain file checkout is never safe here.

This module merges instead of replacing: it fetches the
``data/snapshots`` branch database into a temp file, then copies only
price-history rows (``snapshots`` and ``backfill_closes``) into the
local database, and never touches any other table.

Merge rules:
- Snapshots: one row per item per calendar day — the latest remote
  row for that day. A day the local DB already has a snapshot for is
  skipped, so local data always wins and a second run inserts nothing.
- Backfill closes: ``INSERT OR IGNORE`` on the (league, item, day)
  primary key, so an existing local backfill row is never overwritten.
- The local database file is never replaced, moved or deleted; rows
  are inserted in one transaction, so a failure rolls the merge back.

No Qt here, so tests and the CLI script can use it directly.
"""
from __future__ import annotations

import logging
import sqlite3
import subprocess
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from poe2_market_ml.data.storage import APP_DIR, CACHE_DIR, DB_PATH, MarketDatabase

log = logging.getLogger("poe2_market_ml.sync")

SNAPSHOTS_BRANCH = "data/snapshots"
AUTO_SYNC_MIN_INTERVAL_SECONDS = 24 * 3600
GIT_TIMEOUT_SECONDS = 60


@dataclass
class SyncResult:
    snapshots_seen: int = 0
    snapshots_inserted: int = 0
    backfill_seen: int = 0
    backfill_inserted: int = 0
    source: str = ""
    skipped: str = ""  # non-empty when nothing was merged, and why

    def summary(self) -> str:
        if self.skipped:
            return f"Snapshot sync skipped: {self.skipped}"
        return (f"Snapshot sync: {self.snapshots_inserted} snapshot day(s) "
                f"and {self.backfill_inserted} backfill day(s) merged "
                f"({self.snapshots_seen} snapshot rows and "
                f"{self.backfill_seen} backfill rows seen)")


def _day(ts: int) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(int(ts)))


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (name,),
    ).fetchone()
    return row is not None


def merge_snapshot_db(local_path: Path, remote_path: Path) -> SyncResult:
    """Merge price-history rows from a remote DB file into the local DB.

    Only ``snapshots`` and ``backfill_closes`` are read from the remote
    file; every other table in either file is left alone. Raises
    ValueError on a corrupt or unreadable remote file.
    """
    if not remote_path.is_file():
        raise ValueError(f"remote database not found: {remote_path}")
    remote = sqlite3.connect(f"file:{remote_path}?mode=ro", uri=True, timeout=15)
    try:
        try:
            row = remote.execute("PRAGMA integrity_check").fetchone()
        except sqlite3.Error as exc:
            raise ValueError(f"remote database is not readable: {exc}") from exc
        if not row or row[0] != "ok":
            raise ValueError(f"remote database failed integrity check: {row}")
        has_snapshots = _table_exists(remote, "snapshots")
        has_backfill = _table_exists(remote, "backfill_closes")
        if not has_snapshots and not has_backfill:
            raise ValueError("remote database has no snapshots or backfill_closes table")
        remote_rows = []
        if has_snapshots:
            remote_rows = remote.execute(
                "SELECT fetched_at, league, category, item_id, name, primary_value,"
                " exalt_value, chaos_value, volume_divine, total_change_7d, sparkline_json"
                " FROM snapshots ORDER BY fetched_at DESC"
            ).fetchall()
        remote_backfill = []
        if has_backfill:
            remote_backfill = remote.execute(
                "SELECT league, item_id, name, category, day, primary_value,"
                " exalt_value, chaos_value, volume_divine, fetched_at"
                " FROM backfill_closes"
            ).fetchall()
    finally:
        remote.close()

    result = SyncResult(snapshots_seen=len(remote_rows),
                        backfill_seen=len(remote_backfill),
                        source=str(remote_path))
    db = MarketDatabase(local_path)
    # One row per item per day: the remote file holds hourly snapshots,
    # the daily closes only need the latest one per day, and keeping
    # every hourly row would bloat the local DB for no benefit.
    latest_per_day: dict[tuple, tuple] = {}
    for r in remote_rows:
        try:
            key = (str(r[1]), str(r[3]), _day(r[0]))
        except (TypeError, ValueError):
            continue
        if key not in latest_per_day:
            latest_per_day[key] = r
    with db._connect() as conn:
        local_days = {
            (str(league), str(item_id), str(day))
            for league, item_id, day in conn.execute(
                "SELECT league, item_id, date(fetched_at, 'unixepoch') FROM snapshots"
            ).fetchall()
        }
        to_insert = [r for key, r in latest_per_day.items() if key not in local_days]
        if to_insert:
            conn.executemany(
                "INSERT INTO snapshots (fetched_at, league, category, item_id, name,"
                " primary_value, exalt_value, chaos_value, volume_divine,"
                " total_change_7d, sparkline_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                to_insert,
            )
        result.snapshots_inserted = len(to_insert)
        if remote_backfill:
            cur = conn.executemany(
                "INSERT OR IGNORE INTO backfill_closes (league, item_id, name, category,"
                " day, primary_value, exalt_value, chaos_value, volume_divine, fetched_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                remote_backfill,
            )
            result.backfill_inserted = cur.rowcount
    log.info("snapshot sync merged from %s: %s", remote_path, result.summary())
    return result


def fetch_remote_db(repo_dir: Path, branch: str = SNAPSHOTS_BRANCH) -> Path | None:
    """Fetch the branch DB into a temp file. None when there is nothing to fetch.

    Returns None (not an error) when the repo has no git directory, the
    fetch fails, the branch does not exist, or the branch holds no
    database file. The caller deletes the temp file.
    """
    if not (repo_dir / ".git").exists():
        log.info("snapshot sync: %s is not a git checkout, skipping", repo_dir)
        return None
    try:
        subprocess.run(
            ["git", "fetch", "origin", branch],
            cwd=repo_dir, capture_output=True, text=True,
            timeout=GIT_TIMEOUT_SECONDS, check=True,
        )
        ref = subprocess.run(
            ["git", "rev-parse", "--verify", f"origin/{branch}"],
            cwd=repo_dir, capture_output=True, text=True,
            timeout=GIT_TIMEOUT_SECONDS,
        )
        if ref.returncode != 0:
            log.info("snapshot sync: branch %s does not exist yet, skipping", branch)
            return None
        out = subprocess.run(
            ["git", "show", f"origin/{branch}:market_history.db"],
            cwd=repo_dir, capture_output=True, timeout=GIT_TIMEOUT_SECONDS,
        )
        if out.returncode != 0 or not out.stdout:
            log.info("snapshot sync: branch %s holds no database file, skipping", branch)
            return None
    except (subprocess.SubprocessError, OSError) as exc:
        log.warning("snapshot sync: git fetch failed, keeping local data: %s", exc)
        return None
    tmp = Path(tempfile.mkdtemp(prefix="poe2-snapshots-")) / "market_history.db"
    tmp.write_bytes(out.stdout)
    return tmp


def pull_snapshots(local_db: Path = DB_PATH, repo_dir: Path = APP_DIR,
                   force: bool = False) -> SyncResult | None:
    """Fetch the snapshots branch and merge it into the local DB.

    Returns None when there is nothing to merge (no git checkout, no
    branch, fetch failed). Returns a SyncResult with ``skipped`` set
    when the last sync was less than 24h ago and ``force`` is False.
    Never replaces the local database file.
    """
    db = MarketDatabase(local_db)
    last = db.get_last_snapshot_sync()
    if not force and last and time.time() - last < AUTO_SYNC_MIN_INTERVAL_SECONDS:
        return SyncResult(skipped="already synced within the last 24 hours")
    remote_path = fetch_remote_db(repo_dir)
    if remote_path is None:
        return None
    try:
        result = merge_snapshot_db(local_db, remote_path)
    finally:
        # The remote file may have -wal/-shm sidecars after being opened
        # read-only; remove the whole temp dir, not just the file.
        import shutil

        shutil.rmtree(remote_path.parent, ignore_errors=True)
    db.record_snapshot_sync(int(time.time()))
    return result


@contextmanager
def _single_instance_lock(lock_dir: Path = CACHE_DIR):
    """Non-blocking lock file: yields True when this process holds it.

    Used at startup so a second app instance never merges while the
    first one is running. The lock file lives in the home cache folder
    (writable even when the install folder is root-owned) and is
    released on exit from the context.

    Cross-platform: ``fcntl.flock`` on POSIX, ``msvcrt.locking`` on
    Windows (``fcntl`` does not exist there — importing it at module
    level would break the whole sync module on Windows). If neither
    is available the lock is skipped and True is yielded: the merge
    itself is idempotent and runs in one transaction, so the worst
    case is a wasted second run, not a corrupt database.
    """
    lock_path = lock_dir / "snapshot-sync.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    # Binary mode: msvcrt.locking on Windows requires it.
    handle = lock_path.open("w+b")
    try:
        try:
            import fcntl
        except ImportError:
            fcntl = None  # type: ignore[assignment]
        if fcntl is not None:
            held = False
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                held = True
                yield True
            except BlockingIOError:
                yield False
            finally:
                if held:
                    try:
                        fcntl.flock(handle, fcntl.LOCK_UN)
                    except OSError:
                        pass
            return
        try:
            import msvcrt
        except ImportError:
            msvcrt = None  # type: ignore[assignment]
        if msvcrt is None:
            log.info("snapshot auto-sync: no file locking available, merging without a lock")
            yield True
            return
        held = False
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            held = True
            yield True
        except OSError:
            yield False
        finally:
            if held:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
    finally:
        handle.close()


def maybe_auto_sync(local_db: Path = DB_PATH, repo_dir: Path = APP_DIR) -> SyncResult | None:
    """Startup auto-sync: merge once a day at most, never block startup.

    Called before the main window is built. Skips silently in the
    packaged build (no git checkout there), when another instance
    holds the lock, when the last sync was under 24h ago, and on any
    error — the app always starts with the local DB either way.
    """
    import sys

    if getattr(sys, "frozen", False):
        return None
    try:
        with _single_instance_lock(CACHE_DIR) as held:
            if not held:
                log.info("snapshot auto-sync skipped: another instance is running")
                return None
            return pull_snapshots(local_db, repo_dir)
    except Exception:
        log.exception("snapshot auto-sync failed, continuing with local data")
        return None
