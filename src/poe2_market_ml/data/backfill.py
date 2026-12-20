"""League-launch history backfill from poe.ninja's details endpoint.

The model trains on poe.ninja 7-day sparklines (6 daily returns) plus
local daily closes once an item has >= 8 days of local history. A user
who started the app two days into a league therefore trains on almost
nothing. The details endpoint

    /poe2/api/economy/exchange/current/details?league=...&type=...&id=<detailsId>

returns per-item ``pairs[].history`` — one daily rate per day back to
league launch (9 days for Conquerors of Wraeclast on 20 Dec 2026).
It is UNDOCUMENTED (found via network inspection), so everything here
parses defensively: a bad payload, a missing pair, or a failed
validation skips that item with a logged reason and never breaks the
normal overview load. Nothing in this module runs automatically; the
user starts it from Settings.

Scope: top items by daily volume only (default 50). A full 612-item
backfill in one go would be ~600 requests against an endpoint that
rate-limits hard; the top 50 covers the items the advisor actually
ranks and sells, and each run takes under a minute at one request
every 0.4s.

Validation, per item, before anything is stored:
  * the divine pair is present with >= 2 daily rates, all positive;
  * days are consecutive calendar days with no duplicates;
  * no daily move outside [-95%, +1000%] (an impossible jump);
  * the latest day is within 2 days of today;
  * the series is coherent with the 7-day sparkline we already have:
    at least one pair (divine, exalted or chaos) must reproduce the
    sparkline's daily returns within 1 percentage point. This check
    matters: live testing showed the sparkline tracks the divine pair
    for some items (Chaos Orb, max diff 0.0001) and the chaos pair for
    others (Perfect Jeweller's Orb, divine diff 0.24 but chaos diff
    0.0003), because Divine/Chaos/Exalted rates move against each
    other in the first days of a league. Requiring the divine pair
    alone to match would wrongly reject good data, and requiring no
    check at all would store series that disagree with data we trust.

Stored series go into the ``backfill_closes`` table, marked as
backfilled by the table itself. ``get_daily_closes()`` reads them and
merges them under live snapshots: a live snapshot for the same day
always wins, so backfill data never overwrites a locally collected
close.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

import httpx

from poe2_market_ml.data.fetcher import (
    EXCHANGE_CATEGORIES,
    MarketItem,
    _http_client,
    _retry_delay,
)
from poe2_market_ml.data.storage import MarketDatabase
from poe2_market_ml.domain.ml_engine import closes_returns, sparkline_returns

log = logging.getLogger("poe2_market_ml.backfill")

DETAILS_URL = "https://poe.ninja/poe2/api/economy/exchange/current/details"
# Top-N by daily volume. 50 items is ~35s at the polite delay below and
# covers the items the advisor ranks; the rest keep training on sparklines.
BACKFILL_LIMIT = 50
BACKFILL_DELAY_SECONDS = 0.4
BACKFILL_MAX_ATTEMPTS = 3
# Sparkline points are rounded to 2 decimals, so a series that really
# matches agrees to ~0.001; 0.01 leaves room for rounding only.
SPARKLINE_TOLERANCE = 0.01
MAX_DAILY_JUMP = 10.0  # +1000% in one day is not a real price move
LATEST_DAY_MAX_AGE_DAYS = 2


@dataclass
class BackfillSeries:
    """One item's daily closes, oldest -> newest, in all three currencies."""

    item_id: str
    name: str
    category: str
    days: list[str] = field(default_factory=list)  # "YYYY-MM-DD" (UTC)
    primary: list[float] = field(default_factory=list)  # divine per item
    exalt: list[float] = field(default_factory=list)  # exalted per item
    chaos: list[float] = field(default_factory=list)  # chaos per item
    volumes: list[float] = field(default_factory=list)  # divine-pair daily volume

    def __len__(self) -> int:
        return len(self.days)


@dataclass
class BackfillResult:
    attempted: int = 0
    stored: int = 0
    stored_days: int = 0
    skipped_existing: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)  # (name, reason)

    def summary(self) -> str:
        return (f"backfill: {self.stored} items, {self.stored_days} days stored "
                f"({self.attempted} attempted, {self.skipped_existing} already had history, "
                f"{len(self.failed)} failed validation)")


def _parse_day(ts: Any) -> str | None:
    """'2026-12-19T00:00:00Z' -> '2026-12-19', or None if unparseable."""
    if not isinstance(ts, str):
        return None
    try:
        return datetime.strptime(ts[:10], "%Y-%m-%d").date().isoformat()
    except ValueError:
        return None


def _pair_history(payload: dict[str, Any], pair_id: str) -> list[tuple[str, float, float]] | None:
    """Sorted (day, rate, volume) triples for one pair id, or None if the pair is missing."""
    pairs = payload.get("pairs")
    if not isinstance(pairs, list):
        return None
    for pair in pairs:
        if not isinstance(pair, dict) or pair.get("id") != pair_id:
            continue
        history = pair.get("history")
        if not isinstance(history, list):
            return None
        out: list[tuple[str, float, float]] = []
        for point in history:
            if not isinstance(point, dict):
                continue
            day = _parse_day(point.get("timestamp"))
            try:
                rate = float(point.get("rate"))
                volume = float(point.get("volumePrimaryValue") or 0)
            except (TypeError, ValueError):
                continue
            if day is not None and rate > 0:
                out.append((day, rate, volume))
        out.sort()
        return out
    return None


def parse_details(payload: Any, item: MarketItem) -> tuple[BackfillSeries | None, str]:
    """Parse a details payload into daily closes. Returns (series, reason);
    series is None when the payload is unusable, with the reason why."""
    if not isinstance(payload, dict):
        return None, "details payload is not an object"
    divine = _pair_history(payload, "divine")
    if divine is None:
        if item.item_id == "divine":
            return None, "item is the primary currency (Divine) — no divine price series"
        return None, "no divine pair in details payload"
    days = [d for d, _, _ in divine]
    primary = [r for _, r, _ in divine]
    volumes = [v for _, _, v in divine]
    by_day = {d: r for d, r, _ in divine}

    def _series(pair_id: str) -> list[float]:
        hist = _pair_history(payload, pair_id)
        if hist is None:
            return []
        lookup = {d: r for d, r, _ in hist}
        # A missing day in a secondary pair is filled from the item's
        # current ratio to the divine price — an estimate, and only for
        # the non-primary currencies the model does not train on.
        if pair_id == "exalted":
            ratio = item.exalt_value / item.primary_value_divine if item.primary_value_divine > 0 else 0.0
        else:
            ratio = item.chaos_value / item.primary_value_divine if item.primary_value_divine > 0 else 0.0
        return [lookup.get(d, by_day[d] * ratio) for d in days]

    return BackfillSeries(
        item_id=item.item_id,
        name=item.name,
        category=item.category,
        days=days,
        primary=primary,
        exalt=_series("exalted"),
        chaos=_series("chaos"),
        volumes=volumes,
    ), ""


def validate_series(item: MarketItem, series: BackfillSeries,
                    today: date | None = None) -> str | None:
    """Return None if the series is safe to store, else the reason to skip it."""
    today = today or datetime.now(timezone.utc).date()
    if len(series) < 2:
        return f"only {len(series)} day(s) of history"
    if len(set(series.days)) != len(series.days):
        return "duplicate days in history"
    try:
        parsed = [datetime.strptime(d, "%Y-%m-%d").date() for d in series.days]
    except ValueError:
        return "unparseable day in history"
    for a, b in zip(parsed[:-1], parsed[1:]):
        if (b - a).days != 1:
            return f"missing day(s) between {a} and {b}"
    if any(p <= 0 for p in series.primary):
        return "non-positive divine rate"
    for a, b in zip(series.primary[:-1], series.primary[1:]):
        ret = b / a - 1.0
        if ret < -0.95 or ret > MAX_DAILY_JUMP:
            return f"impossible daily jump {ret:+.0%} in divine price"
    latest = parsed[-1]
    if (today - latest).days > LATEST_DAY_MAX_AGE_DAYS:
        return f"latest day {latest} is more than {LATEST_DAY_MAX_AGE_DAYS} days old"
    # No "latest rate vs overview price" check: the backfilled series ends
    # yesterday while the overview price is today's, and in the first days
    # of a league prices move 5-16% overnight — live testing rejected 11
    # of 50 items on that check alone, all with coherent sparklines.
    # Sparkline coherence below is the cross-check against overview data.
    # Sparkline coherence: the 7-day sparkline must be reproduced by at
    # least one pair's returns (see module docstring for why the pair
    # varies). A series no pair can reproduce disagrees with data we
    # already trust, so it is not stored.
    if len(item.sparkline) >= 7:
        expected = sparkline_returns(item.sparkline)
        if len(expected) == 6:
            matched = False
            for values in (series.primary, series.exalt, series.chaos):
                if len(values) < 7:
                    continue
                got = closes_returns(values[-7:])
                if len(got) == len(expected) and max(abs(a - b) for a, b in zip(got, expected)) <= SPARKLINE_TOLERANCE:
                    matched = True
                    break
            if not matched:
                return "backfilled series disagrees with the 7-day sparkline"
    return None


def details_id_map(db: MarketDatabase, league: str) -> dict[str, str]:
    """item_id -> detailsId from the cached overview payloads.

    The overview line's ``id`` is not the details id (e.g. ``chaos`` vs
    ``chaos-orb``); only ``detailsId`` works on the details endpoint.
    Items with no detailsId in the cache are skipped by the backfill.
    """
    out: dict[str, str] = {}
    for _cat, (_fetched_at, payload) in db.get_cached_many(league, EXCHANGE_CATEGORIES).items():
        for meta in payload.get("items") or []:
            if isinstance(meta, dict) and meta.get("id") and meta.get("detailsId"):
                out[str(meta["id"])] = str(meta["detailsId"])
    return out


def _fetch_details(client: httpx.Client, league: str, category: str,
                   details_id: str, sleep: Callable[[float], None]) -> tuple[dict[str, Any] | None, str]:
    """GET one details payload with retry on rate limits / transient errors.
    Returns (payload, error); a 404 or other non-retryable status is an error, not a retry."""
    params = {"league": league, "type": category, "id": details_id}
    err = "unknown error"
    for attempt in range(BACKFILL_MAX_ATTEMPTS):
        try:
            resp = client.get(DETAILS_URL, params=params)
        except httpx.HTTPError as exc:
            err = f"{type(exc).__name__}: {exc}"
            sleep(_retry_delay(attempt, None))
            continue
        if resp.status_code == 200:
            try:
                payload = resp.json()
            except ValueError:
                return None, "invalid JSON"
            if not isinstance(payload, dict):
                return None, "details payload is not an object"
            return payload, ""
        err = f"HTTP {resp.status_code}"
        if resp.status_code == 429 or resp.status_code >= 500:
            log.warning("details %s: HTTP %s — backing off (attempt %d)", details_id, resp.status_code, attempt + 1)
            sleep(_retry_delay(attempt, resp))
            continue
        return None, err
    return None, err


def backfill_history(db: MarketDatabase, league: str, items: list[MarketItem],
                     details_ids: dict[str, str], limit: int = BACKFILL_LIMIT,
                     sleep: Callable[[float], None] = time.sleep,
                     transport: httpx.BaseTransport | None = None) -> BackfillResult:
    """Backfill the top ``limit`` items by daily volume from league launch.

    Sequential, one request every BACKFILL_DELAY_SECONDS, honouring
    Retry-After on 429s. Never raises for a single bad item: failures
    are collected in result.failed and the run continues.
    """
    result = BackfillResult()
    today = datetime.now(timezone.utc).date()
    candidates = sorted(items, key=lambda it: it.volume_divine, reverse=True)[:limit]
    with _http_client(transport=transport) as client:
        for idx, item in enumerate(candidates):
            details_id = details_ids.get(item.item_id)
            if not details_id:
                result.failed.append((item.name, "no detailsId in cached overview"))
                continue
            existing_days, latest_day = db.backfill_status(league, item.item_id)
            if existing_days >= 8 and latest_day and (today - datetime.strptime(latest_day, "%Y-%m-%d").date()).days <= LATEST_DAY_MAX_AGE_DAYS:
                result.skipped_existing += 1
                continue
            result.attempted += 1
            payload, err = _fetch_details(client, league, item.category, details_id, sleep)
            if payload is None:
                log.warning("backfill %s: details fetch failed: %s", item.name, err)
                result.failed.append((item.name, f"details fetch failed: {err}"))
                continue
            series, reason = parse_details(payload, item)
            if series is None:
                log.warning("backfill %s: unusable details payload: %s", item.name, reason)
                result.failed.append((item.name, reason))
                continue
            reason = validate_series(item, series, today=today)
            if reason is not None:
                log.warning("backfill %s: failed validation: %s", item.name, reason)
                result.failed.append((item.name, reason))
                continue
            db.save_backfill(league, series)
            result.stored += 1
            result.stored_days += len(series)
            log.info("backfill %s: stored %d days (%s to %s)",
                     item.name, len(series), series.days[0], series.days[-1])
            if idx < len(candidates) - 1:
                sleep(BACKFILL_DELAY_SECONDS)
    log.info(result.summary())
    return result
