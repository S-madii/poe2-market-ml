"""SQLite persistence: API cache, price snapshots, stash, watchlist."""
from __future__ import annotations

import json
import sqlite3
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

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
    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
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
    def get_cached(self, league: str, category: str, max_age_seconds: int = CACHE_TTL_SECONDS) -> dict[str, Any] | None:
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
                (league, category, int(time.time()), json.dumps(payload)),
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
            (now, league, cat, iid, name, pv, ev, cv, vol, ch, json.dumps(sp))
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
        """Last primary (divine) value per item per calendar day, ordered oldest -> newest."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT item_id, date(fetched_at, 'unixepoch') AS d, primary_value, fetched_at
                FROM snapshots WHERE league = ? ORDER BY item_id, fetched_at
                """,
                (league,),
            ).fetchall()
        per_item: dict[str, dict[str, float]] = defaultdict(dict)
        for item_id, day, pv, _ in rows:
            per_item[item_id][day] = float(pv)  # later rows overwrite -> close of day
        return {iid: [days[d] for d in sorted(days)] for iid, days in per_item.items()}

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
        with self._connect() as conn:
            row = conn.execute("SELECT qty FROM stash WHERE league = ? AND item_id = ?", (league, item_id)).fetchone()
        current = int(row[0]) if row else 0
        self.upsert_stash(league, item_id, name, current + add_qty)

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

    def delete_shopping(self, league: str, item_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM shopping_list WHERE league = ? AND item_id = ?", (league, item_id))
