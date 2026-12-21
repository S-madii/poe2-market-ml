"""SQLite persistence: API cache, price snapshots, stash, watchlist.

Writable data lives in the user's home folder, not next to the binary
(0.7.1): the packaged install goes to /opt via ``sudo cp -r``, so the
install folder is root-owned and a normal user cannot write there —
the app crashed on startup creating ``cache/logs``. The install
folder is now read-only data only (binary, libraries, shipped icon).
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import time
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping

log = logging.getLogger("poe2_market_ml.storage")

# Install folder: where this file lives (repo root in dev, the bundle
# folder in a PyInstaller build). Read-only at runtime — never written.
APP_DIR = Path(__file__).resolve().parents[3]
INSTALL_DIR = APP_DIR


def _home_dir(env_name: str, default: Path) -> Path:
    """One XDG base dir: the env var when it is set and absolute, else the default under $HOME."""
    raw = os.environ.get(env_name, "").strip()
    if raw:
        candidate = Path(raw)
        if candidate.is_absolute():
            return candidate
    return Path.home() / default


def user_data_dir() -> Path:
    """Where the database lives: $POE2_DATA_DIR, else $XDG_DATA_HOME, else ~/.local/share."""
    override = os.environ.get("POE2_DATA_DIR", "").strip()
    if override:
        return Path(override)
    return _home_dir("XDG_DATA_HOME", Path(".local") / "share") / "poe2-market-ml"


def user_cache_dir() -> Path:
    """Where logs and the icon cache live: $POE2_CACHE_DIR, else $XDG_CACHE_HOME, else ~/.cache."""
    override = os.environ.get("POE2_CACHE_DIR", "").strip()
    if override:
        return Path(override)
    return _home_dir("XDG_CACHE_HOME", Path(".cache")) / "poe2-market-ml"


DATA_DIR = user_data_dir()
CACHE_DIR = user_cache_dir()
DB_PATH = DATA_DIR / "market_history.db"
LOG_DIR = CACHE_DIR / "logs"
ICON_DIR = CACHE_DIR / "icons"
# Where the database lived before 0.7.1: next to the binary (repo root
# in dev, the bundle folder in a packaged install).
LEGACY_DB_PATH = INSTALL_DIR / "market_history.db"


def ensure_user_data_dirs() -> None:
    """Create the home data/cache folders. Never touches the install folder."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)


def migrate_legacy_database(new_path: Path = DB_PATH,
                            legacy_path: Path = LEGACY_DB_PATH) -> bool:
    """Copy a database from its old next-to-the-binary location to the new home location.

    Runs only when the new location has no usable database yet: if the
    new file already exists and is non-empty, the new one wins and the
    old file is left alone. The old file is copied, never moved or
    deleted, so running twice changes nothing and a failed copy leaves
    the old database intact. Uses SQLite's backup API, so a database
    in WAL mode is copied consistently (its -wal sidecar included).
    Returns True when a database was copied.
    """
    try:
        if new_path.resolve() == legacy_path.resolve():
            return False
    except OSError:
        pass
    if not legacy_path.is_file() or legacy_path.stat().st_size == 0:
        return False
    if new_path.is_file() and new_path.stat().st_size > 0:
        return False
    new_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        src = sqlite3.connect(f"file:{legacy_path}?mode=ro", uri=True, timeout=15)
        try:
            dst = sqlite3.connect(new_path, timeout=15)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
    except sqlite3.Error:
        log.warning("legacy database copy failed, falling back to a plain file copy: %s", legacy_path)
        try:
            shutil.copyfile(legacy_path, new_path)
        except OSError:
            log.exception("could not migrate legacy database from %s", legacy_path)
            return False
    log.info("migrated database from %s to %s", legacy_path, new_path)
    return True

CACHE_TTL_SECONDS = 20 * 60
SNAPSHOT_MIN_INTERVAL = 10 * 60
# Schema version. Bump when the schema changes and add a step in _migrate().
SCHEMA_VERSION = 4
SNAPSHOT_RETENTION_DAYS = 90


@dataclass
class StashEntry:
    item_id: str
    name: str
    qty: int
    keep_qty: int


@dataclass
class WatchEntry:
    watch_id: int
    item_id: str
    name: str
    direction: str
    threshold_ex: float
    enabled: bool
    last_triggered_at: int | None
    kind: str = "price"  # "price": cross threshold_ex; "change": move pct % in 24h
    pct: float | None = None


@dataclass
class ShoppingEntry:
    item_id: str
    name: str
    qty: int


class MarketDatabase:
    def __init__(self, db_path: Path = DB_PATH, cache_ttl: int = CACHE_TTL_SECONDS) -> None:
        self.db_path = Path(db_path)
        if self.db_path == DB_PATH:
            # First run after the 0.7.1 move: copy the old next-to-the-
            # binary database into the home folder (copy, never move).
            migrate_legacy_database()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_ttl = cache_ttl
        self._init_db()
        if not self.integrity_check():
            log.error("database failed integrity check: %s", db_path)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Short-lived connection that commits on success, rolls back on error and is always closed.

        (``with sqlite3.connect(...)`` alone only manages the transaction and leaks the handle until GC.)
        Connections are per call so the DB can be used safely from the UI thread and worker threads.
        """
        conn = sqlite3.connect(self.db_path, timeout=15)
        try:
            conn.execute("PRAGMA synchronous=NORMAL")  # safe with WAL, far fewer fsyncs
            with conn:
                yield conn
        finally:
            conn.close()

    def integrity_check(self) -> bool:
        """True when the DB passes SQLite's integrity check."""
        try:
            with self._connect() as conn:
                row = conn.execute("PRAGMA integrity_check").fetchone()
            ok = bool(row and row[0] == "ok")
            if not ok:
                log.error("SQLite integrity check failed: %s", row)
            return ok
        except sqlite3.Error as exc:
            log.error("SQLite integrity check error: %s", exc)
            return False

    def _migrate(self, conn: sqlite3.Connection) -> None:
        """Tiny migration runner. v1 -> v2 adds alerts + net-worth history;
        v2 -> v3 adds the realised-profit ledger (0.4.0); v3 -> v4 adds
        the portfolio history and the 24h-change alert kind (0.6.0).
        Each step runs only if the DB is older than it, so existing DBs
        migrate in place and new DBs get everything via _init_db + this
        runner."""
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        orig_version = version
        if version < 2:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    triggered_at INTEGER NOT NULL,
                    league TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    threshold_ex REAL NOT NULL,
                    price_ex REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_alerts_league_time
                    ON alerts (league, triggered_at);
                CREATE TABLE IF NOT EXISTS net_worth_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    recorded_at INTEGER NOT NULL,
                    league TEXT NOT NULL,
                    holdings_ex REAL NOT NULL,
                    sellable_ex REAL NOT NULL,
                    protected_ex REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_networth_league_time
                    ON net_worth_history (league, recorded_at);
                """
            )
            # Drop duplicate watches (keep the oldest) before the unique index.
            conn.execute(
                """
                DELETE FROM watchlist WHERE id NOT IN (
                    SELECT MIN(id) FROM watchlist
                    GROUP BY league, item_id, direction
                )
                """
            )
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_watchlist_unique"
                " ON watchlist (league, item_id, direction)"
            )
            version = 2
        if version < 3:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sales_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sold_at INTEGER NOT NULL,
                    league TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT '',
                    qty INTEGER NOT NULL,
                    price_each_ex REAL NOT NULL,
                    cost_each_ex REAL,  -- NULL = unknown cost (never 0 by accident)
                    notes TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_sales_league_time
                    ON sales_ledger (league, sold_at);
                CREATE INDEX IF NOT EXISTS idx_sales_league_item
                    ON sales_ledger (league, item_id);
                """
            )
            version = 3
        if version < 4:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS portfolio_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    recorded_at INTEGER NOT NULL,
                    league TEXT NOT NULL,
                    total_ex REAL NOT NULL,
                    total_divine REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_portfolio_league_time
                    ON portfolio_history (league, recorded_at);
                """
            )
            for table, col, ddl in (
                ("watchlist", "kind", "TEXT NOT NULL DEFAULT 'price'"),
                ("watchlist", "pct", "REAL"),
                ("alerts", "kind", "TEXT NOT NULL DEFAULT 'price'"),
                ("alerts", "pct", "REAL"),
            ):
                existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
                if col not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
            version = 4
        if version != orig_version:
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            log.info("migrated database schema v%s -> v%s", orig_version, SCHEMA_VERSION)

    def prune_snapshots(self, retention_days: int = SNAPSHOT_RETENTION_DAYS) -> int:
        """Delete snapshots older than retention_days; returns rows removed."""
        cutoff = int(time.time()) - retention_days * 86400
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM snapshots WHERE fetched_at < ?", (cutoff,))
            removed = cur.rowcount
        if removed:
            # VACUUM cannot run inside a transaction, so use a separate
            # autocommit connection.
            try:
                conn = sqlite3.connect(self.db_path, timeout=15, isolation_level=None)
                try:
                    conn.execute("VACUUM")
                finally:
                    conn.close()
            except sqlite3.Error as exc:
                log.warning("VACUUM after pruning failed (data was still pruned): %s", exc)
            log.info("pruned %d snapshots older than %d days", removed, retention_days)
        return removed

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")  # persistent DB setting - only needs to be set once
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS api_cache (
                    league TEXT NOT NULL,
                    category TEXT NOT NULL,
                    fetched_at INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    PRIMARY KEY (league, category)
                );
                CREATE TABLE IF NOT EXISTS snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fetched_at INTEGER NOT NULL,
                    league TEXT NOT NULL,
                    category TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    primary_value REAL NOT NULL,
                    exalt_value REAL NOT NULL,
                    chaos_value REAL NOT NULL,
                    volume_divine REAL NOT NULL,
                    total_change_7d REAL NOT NULL,
                    sparkline_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_snapshots_item
                    ON snapshots (league, item_id, fetched_at);
                CREATE INDEX IF NOT EXISTS idx_snapshots_league_time
                    ON snapshots (league, fetched_at);
                -- Expression index for get_daily_closes(): its GROUP BY is
                -- on (item_id, date(fetched_at)), which neither index above
                -- can serve, so on a large snapshots table it fell back to
                -- a full scan + sort. Added in 0.3.2.
                CREATE INDEX IF NOT EXISTS idx_snapshots_daily
                    ON snapshots (league, item_id, date(fetched_at, 'unixepoch'));
                -- League-launch backfill (0.5.0): daily closes fetched
                -- from poe.ninja's details endpoint, one row per item per
                -- day. Kept in its own table so a backfilled row can never
                -- overwrite a live snapshot: get_daily_closes() reads this
                -- table only for days with no live snapshot.
                CREATE TABLE IF NOT EXISTS backfill_closes (
                    league TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    day TEXT NOT NULL,
                    primary_value REAL NOT NULL,
                    exalt_value REAL NOT NULL,
                    chaos_value REAL NOT NULL,
                    volume_divine REAL NOT NULL,
                    fetched_at INTEGER NOT NULL,
                    PRIMARY KEY (league, item_id, day)
                );
                CREATE TABLE IF NOT EXISTS stash (
                    league TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    qty INTEGER NOT NULL DEFAULT 0,
                    keep_qty INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (league, item_id)
                );
                CREATE TABLE IF NOT EXISTS watchlist (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    league TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    threshold_ex REAL NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_triggered_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS shopping_list (
                    league TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    qty INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY (league, item_id)
                );
                -- Snapshot sync state (0.5.1): one row per key, e.g. the
                -- last successful merge of the GitHub Actions snapshots
                -- branch. A plain table, not a schema version bump: it
                -- is created here for new and existing DBs alike.
                CREATE TABLE IF NOT EXISTS sync_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            # Migrations run after the v1 tables exist (the v2 unique index
            # on watchlist needs that table to be there first).
            self._migrate(conn)

    # snapshot sync state (0.5.1): when the snapshots branch was last
    # merged into this DB. Stored in the DB (not QSettings) so the CLI
    # script and the app share the same once-a-day record.
    def get_last_snapshot_sync(self) -> int | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM sync_state WHERE key = 'last_snapshot_sync_at'"
            ).fetchone()
        if not row:
            return None
        try:
            return int(row[0])
        except (TypeError, ValueError):
            return None

    def record_snapshot_sync(self, when: int | None = None) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO sync_state (key, value) VALUES ('last_snapshot_sync_at', ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(when if when is not None else int(time.time())),),
            )

    # cache
    def get_cached(self, league: str, category: str, max_age_seconds: int | None = None) -> dict[str, Any] | None:
        max_age_seconds = self.cache_ttl if max_age_seconds is None else max_age_seconds
        with self._connect() as conn:
            row = conn.execute(
                "SELECT fetched_at, payload_json FROM api_cache WHERE league = ? AND category = ?",
                (league, category),
            ).fetchone()
        if not row:
            return None
        fetched_at, payload_json = row
        if time.time() - fetched_at > max_age_seconds:
            return None
        try:
            return json.loads(payload_json)
        except json.JSONDecodeError:
            log.warning("corrupt cache row for %s/%s — treating as not cached", league, category)
            return None

    def save_cache(self, league: str, category: str, payload: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO api_cache (league, category, fetched_at, payload_json)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(league, category) DO UPDATE SET
                    fetched_at = excluded.fetched_at,
                    payload_json = excluded.payload_json
                """,
                (league, category, int(time.time()), json.dumps(payload, separators=(",", ":"))),
            )

    def get_cached_many(self, league: str, categories: Iterable[str]) -> dict[str, tuple[int, dict[str, Any]]]:
        """All cached payloads (any age) for the given categories in one query: {category: (fetched_at, payload)}."""
        cats = list(categories)
        if not cats:
            return {}
        marks = ",".join("?" * len(cats))
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT category, fetched_at, payload_json FROM api_cache WHERE league = ? AND category IN ({marks})",
                (league, *cats),
            ).fetchall()
        out: dict[str, tuple[int, dict[str, Any]]] = {}
        for cat, fetched_at, payload_json in rows:
            try:
                out[cat] = (int(fetched_at), json.loads(payload_json))
            except json.JSONDecodeError:
                continue  # corrupt row - treat as not cached
        return out

    def save_cache_many(self, league: str, payloads: Mapping[str, dict[str, Any]]) -> None:
        if not payloads:
            return
        now = int(time.time())
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO api_cache (league, category, fetched_at, payload_json)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(league, category) DO UPDATE SET
                    fetched_at = excluded.fetched_at,
                    payload_json = excluded.payload_json
                """,
                [(league, cat, now, json.dumps(p, separators=(",", ":"))) for cat, p in payloads.items()],
            )

    def get_last_fetch_time(self, league: str) -> int | None:
        with self._connect() as conn:
            row = conn.execute("SELECT MAX(fetched_at) FROM api_cache WHERE league = ?", (league,)).fetchone()
        return int(row[0]) if row and row[0] else None

    # snapshots
    def last_snapshot_time(self, league: str) -> int | None:
        with self._connect() as conn:
            row = conn.execute("SELECT MAX(fetched_at) FROM snapshots WHERE league = ?", (league,)).fetchone()
        return int(row[0]) if row and row[0] else None

    def save_snapshots(self, league: str, rows: Iterable[tuple]) -> bool:
        """rows: (category, item_id, name, primary, exalt, chaos, volume, change7d, sparkline_list)."""
        last = self.last_snapshot_time(league)
        now = int(time.time())
        if last and now - last < SNAPSHOT_MIN_INTERVAL:
            return False
        payload = [
            (now, league, cat, iid, name, pv, ev, cv, vol, ch, json.dumps(sp, separators=(",", ":")))
            for (cat, iid, name, pv, ev, cv, vol, ch, sp) in rows
        ]
        if not payload:
            return False
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO snapshots (
                    fetched_at, league, category, item_id, name, primary_value,
                    exalt_value, chaos_value, volume_divine, total_change_7d, sparkline_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                payload,
            )
        return True

    def snapshot_stats(self, league: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*), COUNT(DISTINCT fetched_at), MIN(fetched_at), MAX(fetched_at) FROM snapshots WHERE league = ?",
                (league,),
            ).fetchone()
        rows, pulls, first, last = row if row else (0, 0, None, None)
        span_h = ((last - first) / 3600.0) if first and last else 0.0
        return {"rows": rows or 0, "pulls": pulls or 0, "first": first, "last": last, "span_hours": span_h}

    def get_item_history(self, league: str, item_id: str) -> list[tuple[int, float]]:
        # UI-thread read (detail chart, on every selection): use the
        # read-only connection so it never holds a transaction open
        # while the UI is redrawing.
        with self._read_conn() as conn:
            rows = conn.execute(
                "SELECT fetched_at, exalt_value FROM snapshots WHERE league = ? AND item_id = ? ORDER BY fetched_at",
                (league, item_id),
            ).fetchall()
        return [(int(t), float(v)) for t, v in rows]

    @contextmanager
    def _read_conn(self) -> Iterator[sqlite3.Connection]:
        """Read-only, autocommit connection for pure SELECTs.

        The normal _connect() opens a transaction (``with conn:``), so a
        long read holds a WAL snapshot while the UI thread writes (stash,
        net worth, …) — and a writer waiting on the read transaction can
        stall the UI. Reads that need no transaction use this instead:
        no snapshot is held, and a 5s busy timeout bounds lock waits.
        """
        conn = sqlite3.connect(self.db_path, timeout=5, isolation_level=None)
        try:
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA query_only = ON")
            yield conn
        finally:
            conn.close()

    # backfill (0.5.0): daily closes fetched from league launch via the
    # poe.ninja details endpoint — see data/backfill.py.
    def save_backfill(self, league: str, series: Any) -> None:
        """Store one validated backfill series (one row per day)."""
        now = int(time.time())
        rows = [
            (league, series.item_id, series.name, series.category, day,
             float(pv), float(ev), float(cv), float(vol), now)
            for day, pv, ev, cv, vol in zip(
                series.days, series.primary, series.exalt, series.chaos, series.volumes)
        ]
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO backfill_closes (
                    league, item_id, name, category, day, primary_value,
                    exalt_value, chaos_value, volume_divine, fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(league, item_id, day) DO UPDATE SET
                    primary_value = excluded.primary_value,
                    exalt_value = excluded.exalt_value,
                    chaos_value = excluded.chaos_value,
                    volume_divine = excluded.volume_divine,
                    fetched_at = excluded.fetched_at
                """,
                rows,
            )

    def backfill_status(self, league: str, item_id: str) -> tuple[int, str | None]:
        """(distinct backfilled days, latest backfilled day) for one item."""
        with self._read_conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*), MAX(day) FROM backfill_closes WHERE league = ? AND item_id = ?",
                (league, item_id),
            ).fetchone()
        return (int(row[0]), str(row[1])) if row and row[0] else (0, None)

    def get_backfill_closes(self, league: str) -> dict[str, dict[str, float]]:
        """{item_id: {day: primary (divine) value}} for backfilled days, oldest first."""
        with self._read_conn() as conn:
            rows = conn.execute(
                "SELECT item_id, day, primary_value FROM backfill_closes "
                "WHERE league = ? ORDER BY item_id, day",
                (league,),
            ).fetchall()
        out: dict[str, dict[str, float]] = defaultdict(dict)
        for item_id, day, pv in rows:
            out[item_id][day] = float(pv)
        return out

    def snapshot_distinct_days(self, league: str) -> int:
        """How many distinct calendar days of history exist for a league.

        Cheap (one aggregate over the league/time index, ~5ms on a 20k-row
        table): MLWorker uses it to decide whether daily closes are even
        usable before running the full query. Backfilled days count too:
        without them the worker would skip closes for a user with 2 live
        days and 9 backfilled ones.
        """
        with self._read_conn() as conn:
            live = conn.execute(
                "SELECT date(fetched_at, 'unixepoch') FROM snapshots WHERE league = ?",
                (league,),
            ).fetchall()
            backfilled = conn.execute(
                "SELECT day FROM backfill_closes WHERE league = ?", (league,)
            ).fetchall()
        return len({r[0] for r in live} | {r[0] for r in backfilled})

    def get_daily_closes(self, league: str) -> dict[str, list[float]]:
        """Last primary (divine) value per item per calendar day, ordered oldest -> newest.

        The "last row of each day" reduction runs inside SQLite so we only pull one row per item-day
        instead of every hourly snapshot.

        0.3.3: rewritten as a window function. The previous version joined
        the snapshots table to a GROUP BY subquery on ``s.id = last_id``;
        SQLite had no index for that join (EXPLAIN QUERY PLAN: ``SCAN
        last``), so it re-scanned the ~1,200-row subquery for every one of
        the ~20,000 snapshot rows — 56.9s on a realistic 33-pull DB, 29.9s
        on the user's machine, for 1,224 returned rows. The window
        version uses idx_snapshots_daily and takes ~0.02s on the same DB.
        Identical result: last row (max id) per item per day.
        """
        started = time.monotonic()
        with self._read_conn() as conn:
            rows = conn.execute(
                """
                SELECT item_id, d, primary_value FROM (
                    SELECT item_id, date(fetched_at, 'unixepoch') AS d,
                           primary_value, fetched_at,
                           ROW_NUMBER() OVER (
                               PARTITION BY item_id, date(fetched_at, 'unixepoch')
                               ORDER BY id DESC
                           ) AS rn
                    FROM snapshots WHERE league = ?
                ) WHERE rn = 1
                ORDER BY item_id, fetched_at
                """,
                (league,),
            ).fetchall()
        per_item: dict[str, dict[str, float]] = defaultdict(dict)
        for item_id, day, pv in rows:
            per_item[item_id][day] = float(pv)  # dict keeps insertion (chronological) order
        # 0.5.0 backfill: fill days with no live snapshot from
        # backfill_closes. A live close for the same day always wins —
        # backfill data never overwrites a locally collected close.
        for item_id, days in self.get_backfill_closes(league).items():
            merged = dict(days)
            merged.update(per_item.get(item_id, {}))
            per_item[item_id] = dict(sorted(merged.items()))
        out = {iid: list(days.values()) for iid, days in per_item.items()}
        log.info("get_daily_closes(%r): %d rows -> %d items, %d points in %.2fs",
                 league, len(rows), len(out), sum(len(v) for v in out.values()),
                 time.monotonic() - started)
        return out

    def get_daily_volumes(self, league: str) -> dict[str, list[float]]:
        """Last 24h traded volume (Divine) per item per calendar day, oldest -> newest.

        0.7.7: mirrors get_daily_closes() exactly (same window function,
        same backfill merge, live snapshot wins) so closes and volumes
        stay aligned day by day. The ML volume-spike feature divides
        today's volume by the median of the recent days' volumes.
        """
        started = time.monotonic()
        with self._read_conn() as conn:
            rows = conn.execute(
                """
                SELECT item_id, d, volume_divine FROM (
                    SELECT item_id, date(fetched_at, 'unixepoch') AS d,
                           volume_divine, fetched_at,
                           ROW_NUMBER() OVER (
                               PARTITION BY item_id, date(fetched_at, 'unixepoch')
                               ORDER BY id DESC
                           ) AS rn
                    FROM snapshots WHERE league = ?
                ) WHERE rn = 1
                ORDER BY item_id, fetched_at
                """,
                (league,),
            ).fetchall()
        per_item: dict[str, dict[str, float]] = defaultdict(dict)
        for item_id, day, vol in rows:
            per_item[item_id][day] = float(vol)
        for item_id, days in self.get_backfill_volumes(league).items():
            merged = dict(days)
            merged.update(per_item.get(item_id, {}))
            per_item[item_id] = dict(sorted(merged.items()))
        out = {iid: list(days.values()) for iid, days in per_item.items()}
        log.info("get_daily_volumes(%r): %d rows -> %d items, %d points in %.2fs",
                 league, len(rows), len(out), sum(len(v) for v in out.values()),
                 time.monotonic() - started)
        return out

    def get_backfill_volumes(self, league: str) -> dict[str, dict[str, float]]:
        """{item_id: {day: volume_divine}} for backfilled days, oldest first."""
        with self._read_conn() as conn:
            rows = conn.execute(
                "SELECT item_id, day, volume_divine FROM backfill_closes "
                "WHERE league = ? ORDER BY item_id, day",
                (league,),
            ).fetchall()
        out: dict[str, dict[str, float]] = defaultdict(dict)
        for item_id, day, vol in rows:
            out[item_id][day] = float(vol)
        return out

    # stash
    def get_stash(self, league: str) -> list[StashEntry]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT item_id, name, qty, keep_qty FROM stash WHERE league = ? ORDER BY name", (league,)
            ).fetchall()
        return [StashEntry(r[0], r[1], int(r[2]), int(r[3])) for r in rows]

    def upsert_stash(self, league: str, item_id: str, name: str, qty: int, keep_qty: int | None = None) -> None:
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT keep_qty FROM stash WHERE league = ? AND item_id = ?", (league, item_id)
            ).fetchone()
            keep = keep_qty if keep_qty is not None else (int(existing[0]) if existing else 0)
            conn.execute(
                """
                INSERT INTO stash (league, item_id, name, qty, keep_qty) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(league, item_id) DO UPDATE SET name = excluded.name, qty = excluded.qty,
                    keep_qty = excluded.keep_qty
                """,
                (league, item_id, name, max(0, qty), max(0, keep)),
            )

    def add_to_stash(self, league: str, item_id: str, name: str, add_qty: int) -> None:
        """Atomically add (or subtract) units; never drops below 0 and keeps the existing keep_qty."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO stash (league, item_id, name, qty, keep_qty) VALUES (?, ?, ?, MAX(0, ?), 0)
                ON CONFLICT(league, item_id) DO UPDATE SET name = excluded.name,
                    qty = MAX(0, stash.qty + ?)
                """,
                (league, item_id, name, add_qty, add_qty),
            )

    def set_keep_many(self, league: str, keep_by_item: Mapping[str, int]) -> int:
        """Bulk-update keep_qty (clamped to 0..qty) in a single transaction. Returns rows changed."""
        if not keep_by_item:
            return 0
        with self._connect() as conn:
            cur = conn.executemany(
                "UPDATE stash SET keep_qty = MAX(0, MIN(qty, ?)) WHERE league = ? AND item_id = ?",
                [(int(k), league, iid) for iid, k in keep_by_item.items()],
            )
            return cur.rowcount

    def reset_keep(self, league: str) -> int:
        with self._connect() as conn:
            return conn.execute(
                "UPDATE stash SET keep_qty = 0 WHERE league = ? AND keep_qty != 0", (league,)
            ).rowcount

    def delete_stash(self, league: str, item_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM stash WHERE league = ? AND item_id = ?", (league, item_id))

    # watchlist
    def get_watchlist(self, league: str) -> list[WatchEntry]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, item_id, name, direction, threshold_ex, enabled, last_triggered_at, kind, pct"
                " FROM watchlist WHERE league = ? ORDER BY name",
                (league,),
            ).fetchall()
        return [WatchEntry(int(r[0]), r[1], r[2], r[3], float(r[4]), bool(r[5]), r[6],
                         r[7] or "price", None if r[8] is None else float(r[8])) for r in rows]

    def add_watch(self, league: str, item_id: str, name: str, direction: str, threshold_ex: float,
                  kind: str = "price", pct: float | None = None) -> bool:
        """Insert a watch; returns False when an identical watch already exists."""
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO watchlist (league, item_id, name, direction, threshold_ex, kind, pct)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (league, item_id, name, direction, threshold_ex, kind, pct),
            )
            if cur.rowcount == 0:
                # Same item+direction exists — update its threshold instead of duplicating.
                conn.execute(
                    "UPDATE watchlist SET threshold_ex = ?, name = ?, kind = ?, pct = ?"
                    " WHERE league = ? AND item_id = ? AND direction = ?",
                    (threshold_ex, name, kind, pct, league, item_id, direction),
                )
                return False
            return True

    # alert history (new in 0.3.0 — alerts used to be notified once and lost)
    @dataclass
    class AlertRecord:
        triggered_at: int
        item_id: str
        name: str
        direction: str
        threshold_ex: float
        price_ex: float
        kind: str = "price"
        pct: float | None = None

    def record_alert(self, league: str, item_id: str, name: str, direction: str, threshold_ex: float,
                     price_ex: float, kind: str = "price", pct: float | None = None) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO alerts (triggered_at, league, item_id, name, direction, threshold_ex, price_ex, kind, pct)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (int(time.time()), league, item_id, name, direction, threshold_ex, price_ex, kind, pct),
            )

    def get_alert_history(self, league: str, limit: int = 100) -> list["MarketDatabase.AlertRecord"]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT triggered_at, item_id, name, direction, threshold_ex, price_ex, kind, pct FROM alerts"
                " WHERE league = ? ORDER BY triggered_at DESC LIMIT ?",
                (league, limit),
            ).fetchall()
        return [self.AlertRecord(int(r[0]), r[1], r[2], r[3], float(r[4]), float(r[5]),
                                 r[6] or "price", None if r[7] is None else float(r[7])) for r in rows]

    def clear_alert_history(self, league: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM alerts WHERE league = ?", (league,))

    # net-worth history (new in 0.3.0)
    def record_net_worth(self, league: str, holdings_ex: float, sellable_ex: float, protected_ex: float) -> None:
        """Record one net-worth point, at most once an hour."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT MAX(recorded_at) FROM net_worth_history WHERE league = ?", (league,)
            ).fetchone()
            if row and row[0] and int(time.time()) - int(row[0]) < 3600:
                return
            conn.execute(
                "INSERT INTO net_worth_history (recorded_at, league, holdings_ex, sellable_ex, protected_ex)"
                " VALUES (?, ?, ?, ?, ?)",
                (int(time.time()), league, holdings_ex, sellable_ex, protected_ex),
            )

    def get_net_worth_history(self, league: str, limit: int = 90) -> list[tuple[int, float, float, float]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT recorded_at, holdings_ex, sellable_ex, protected_ex FROM net_worth_history"
                " WHERE league = ? ORDER BY recorded_at DESC LIMIT ?",
                (league, limit),
            ).fetchall()
        return [(int(r[0]), float(r[1]), float(r[2]), float(r[3])) for r in rows]

    # portfolio history (new in 0.6.0): one total-value point per day.
    def record_portfolio_history(self, league: str, total_ex: float, total_divine: float) -> None:
        """Record one portfolio point, at most once per calendar day."""
        import datetime as _dt

        today = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d")
        with self._connect() as conn:
            row = conn.execute(
                "SELECT MAX(recorded_at) FROM portfolio_history WHERE league = ?", (league,)
            ).fetchone()
            if row and row[0]:
                last_day = _dt.datetime.fromtimestamp(int(row[0]), _dt.timezone.utc).strftime("%Y-%m-%d")
                if last_day == today:
                    return
            conn.execute(
                "INSERT INTO portfolio_history (recorded_at, league, total_ex, total_divine)"
                " VALUES (?, ?, ?, ?)",
                (int(time.time()), league, float(total_ex), float(total_divine)),
            )

    def get_portfolio_history(self, league: str, limit: int = 90) -> list[tuple[int, float, float]]:
        """(recorded_at, total_ex, total_divine), oldest first."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT recorded_at, total_ex, total_divine FROM portfolio_history"
                " WHERE league = ? ORDER BY recorded_at ASC LIMIT ?",
                (league, limit),
            ).fetchall()
        return [(int(r[0]), float(r[1]), float(r[2])) for r in rows]

    # realised-profit ledger (new in 0.4.0)
    def add_sale(self, league: str, item_id: str, name: str, category: str, qty: int,
                 price_each_ex: float, cost_each_ex: float | None, notes: str = "",
                 sold_at: int | None = None) -> int:
        from poe2_market_ml.domain.ledger import SaleRecord, validate_sale

        sale = SaleRecord(sold_at=sold_at or int(time.time()), league=league, item_id=item_id,
                          name=name, category=category, qty=qty, price_each_ex=price_each_ex,
                          cost_each_ex=cost_each_ex, notes=notes)
        validate_sale(sale)
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO sales_ledger (sold_at, league, item_id, name, category, qty,"
                " price_each_ex, cost_each_ex, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (sale.sold_at, league, item_id, name, category, qty, price_each_ex, cost_each_ex, notes),
            )
            return int(cur.lastrowid)

    def get_sales(self, league: str, limit: int = 500) -> list:
        from poe2_market_ml.domain.ledger import SaleRecord

        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, sold_at, league, item_id, name, category, qty, price_each_ex,"
                " cost_each_ex, notes FROM sales_ledger WHERE league = ?"
                " ORDER BY sold_at DESC, id DESC LIMIT ?",
                (league, limit),
            ).fetchall()
        return [SaleRecord(int(r[0]), int(r[1]), r[2], r[3], r[4], r[5], int(r[6]),
                           float(r[7]), None if r[8] is None else float(r[8]), r[9]) for r in rows]

    def get_sale(self, sale_id: int):
        """One sale by id, or None. Used by the Sold undo (0.5.0)."""
        from poe2_market_ml.domain.ledger import SaleRecord

        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, sold_at, league, item_id, name, category, qty, price_each_ex,"
                " cost_each_ex, notes FROM sales_ledger WHERE id = ?",
                (sale_id,),
            ).fetchone()
        if not row:
            return None
        return SaleRecord(int(row[0]), int(row[1]), row[2], row[3], row[4], row[5], int(row[6]),
                          float(row[7]), None if row[8] is None else float(row[8]), row[9])

    def delete_sale(self, sale_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM sales_ledger WHERE id = ?", (sale_id,))

    def delete_watch(self, watch_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM watchlist WHERE id = ?", (watch_id,))

    def set_watch_enabled(self, watch_id: int, enabled: bool) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE watchlist SET enabled = ? WHERE id = ?", (1 if enabled else 0, watch_id))

    def mark_watch_triggered(self, watch_id: int) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE watchlist SET last_triggered_at = ? WHERE id = ?", (int(time.time()), watch_id))

    # shopping list
    def get_shopping_list(self, league: str) -> list[ShoppingEntry]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT item_id, name, qty FROM shopping_list WHERE league = ? ORDER BY name",
                (league,),
            ).fetchall()
        return [ShoppingEntry(r[0], r[1], int(r[2])) for r in rows]

    def upsert_shopping(self, league: str, item_id: str, name: str, qty: int) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO shopping_list (league, item_id, name, qty) VALUES (?, ?, ?, ?)
                ON CONFLICT(league, item_id) DO UPDATE SET name = excluded.name, qty = excluded.qty
                """,
                (league, item_id, name, max(1, qty)),
            )

    def add_to_shopping(self, league: str, item_id: str, name: str, add_qty: int = 1) -> None:
        """Atomically increment a shopping-list entry (created with qty >= 1)."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO shopping_list (league, item_id, name, qty) VALUES (?, ?, ?, MAX(1, ?))
                ON CONFLICT(league, item_id) DO UPDATE SET name = excluded.name,
                    qty = MAX(1, shopping_list.qty + ?)
                """,
                (league, item_id, name, add_qty, add_qty),
            )

    def delete_shopping(self, league: str, item_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM shopping_list WHERE league = ? AND item_id = ?", (league, item_id))
