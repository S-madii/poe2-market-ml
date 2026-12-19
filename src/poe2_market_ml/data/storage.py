"""SQLite persistence: API cache, price snapshots, stash, watchlist."""
from __future__ import annotations

import json
import sqlite3
import time
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping

APP_DIR = Path(__file__).resolve().parents[3]
DB_PATH = APP_DIR / "market_history.db"

CACHE_TTL_SECONDS = 20 * 60
SNAPSHOT_MIN_INTERVAL = 10 * 60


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


@dataclass
class ShoppingEntry:
    item_id: str
    name: str
    qty: int


class MarketDatabase:
    def __init__(self, db_path: Path = DB_PATH, cache_ttl: int = CACHE_TTL_SECONDS) -> None:
        self.db_path = db_path
        self.cache_ttl = cache_ttl
        self._init_db()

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
                """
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
        return json.loads(payload_json)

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
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT fetched_at, exalt_value FROM snapshots WHERE league = ? AND item_id = ? ORDER BY fetched_at",
                (league, item_id),
            ).fetchall()
        return [(int(t), float(v)) for t, v in rows]

    def get_daily_closes(self, league: str) -> dict[str, list[float]]:
        """Last primary (divine) value per item per calendar day, ordered oldest -> newest.

        The "last row of each day" reduction runs inside SQLite so we only pull one row per item-day
        instead of every hourly snapshot.
        """
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT s.item_id, date(s.fetched_at, 'unixepoch') AS d, s.primary_value
                FROM snapshots AS s
                JOIN (
                    SELECT item_id, MAX(fetched_at) AS last_at
                    FROM snapshots
                    WHERE league = ?
                    GROUP BY item_id, date(fetched_at, 'unixepoch')
                ) AS last ON s.item_id = last.item_id AND s.fetched_at = last.last_at
                WHERE s.league = ?
                ORDER BY s.item_id, s.fetched_at, s.id
                """,
                (league, league),
            ).fetchall()
        per_item: dict[str, dict[str, float]] = defaultdict(dict)
        for item_id, day, pv in rows:
            per_item[item_id][day] = float(pv)  # dict keeps insertion (chronological) order
        return {iid: list(days.values()) for iid, days in per_item.items()}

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
                "SELECT id, item_id, name, direction, threshold_ex, enabled, last_triggered_at FROM watchlist WHERE league = ? ORDER BY name",
                (league,),
            ).fetchall()
        return [WatchEntry(int(r[0]), r[1], r[2], r[3], float(r[4]), bool(r[5]), r[6]) for r in rows]

    def add_watch(self, league: str, item_id: str, name: str, direction: str, threshold_ex: float) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO watchlist (league, item_id, name, direction, threshold_ex) VALUES (?, ?, ?, ?, ?)",
                (league, item_id, name, direction, threshold_ex),
            )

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
