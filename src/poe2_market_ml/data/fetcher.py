"""poe.ninja PoE 2 Currency Exchange client."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any, Callable

import httpx

from poe2_market_ml.data.storage import MarketDatabase

BASE_URL = "https://poe.ninja/poe2/api/economy/exchange/current/overview"
DEFAULT_LEAGUE = "Conquerors of Wraeclast"
USER_AGENT = "poe2-market-ml/0.2 (personal desktop tool)"

EXCHANGE_CATEGORIES = [
    "Currency",
    "UncutGems",
    "Runes",
    "SoulCores",
    "Forgemarks",
    "Essences",
    "Fragments",
    "Delirium",
    "Breach",
    "Ritual",
    "Expedition",
    "LineageSupportGems",
]

# Network tuning: a few parallel requests keeps a full refresh fast while staying polite to poe.ninja.
MAX_WORKERS = 4
MAX_ATTEMPTS = 3
BACKOFF_BASE_SECONDS = 0.75
MAX_RETRY_AFTER_SECONDS = 10.0
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
REQUEST_TIMEOUT = httpx.Timeout(12.0, connect=6.0)

# Fallback divine-denominated rates used when the Currency category is unavailable.
FALLBACK_EXALT_DIV = 0.004
FALLBACK_CHAOS_DIV = 0.048


@dataclass
class MarketItem:
    item_id: str
    name: str
    category: str
    primary_value_divine: float
    exalt_value: float
    chaos_value: float
    volume_divine: float
    max_volume_currency: str
    max_volume_rate: float
    total_change_7d: float
    sparkline: list[float] = field(default_factory=list)
    image_url: str = ""


@dataclass
class MarketData:
    items: list[MarketItem]
    rates: dict[str, float]
    from_network: bool
    errors: list[str]

    @cached_property
    def by_id(self) -> dict[str, MarketItem]:
        """Built once and reused (callers look items up by id very frequently)."""
        return {it.item_id: it for it in self.items}


def _to_float(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _retry_delay(attempt: int, resp: httpx.Response | None) -> float:
    if resp is not None:
        retry_after = resp.headers.get("Retry-After")
        if retry_after:
            try:
                return min(MAX_RETRY_AFTER_SECONDS, max(0.0, float(retry_after)))
            except ValueError:
                pass
    return BACKOFF_BASE_SECONDS * (2 ** attempt)


def compute_rates(currency_payload: dict[str, Any] | None) -> dict[str, float]:
    exalt_div, chaos_div = FALLBACK_EXALT_DIV, FALLBACK_CHAOS_DIV
    for line in (currency_payload or {}).get("lines", []):
        pv = _to_float(line.get("primaryValue"))
        if pv <= 0:
            continue
        if line.get("id") == "exalted":
            exalt_div = pv
        elif line.get("id") == "chaos":
            chaos_div = pv
    return {
        "exalt_div": exalt_div,
        "chaos_div": chaos_div,
        "exalts_per_divine": 1.0 / exalt_div,
        "chaos_per_divine": 1.0 / chaos_div,
        "exalts_per_chaos": chaos_div / exalt_div,
    }


def parse_items(raw: dict[str, dict[str, Any]], rates: dict[str, float]) -> list[MarketItem]:
    exalt_div, chaos_div = rates["exalt_div"], rates["chaos_div"]
    items: list[MarketItem] = []
    for cat, payload in raw.items():
        meta = {m["id"]: m for m in payload.get("items", []) if isinstance(m, dict) and "id" in m}
        for line in payload.get("lines", []):
            iid = line.get("id")
            pv = _to_float(line.get("primaryValue"))
            if not iid or pv <= 0:
                continue
            spark = line.get("sparkline") or {}
            m = meta.get(iid, {})
            items.append(
                MarketItem(
                    item_id=iid,
                    name=m.get("name") or iid.replace("-", " ").title(),
                    category=cat,
                    primary_value_divine=pv,
                    exalt_value=pv / exalt_div,
                    chaos_value=pv / chaos_div,
                    volume_divine=_to_float(line.get("volumePrimaryValue")),
                    max_volume_currency=str(line.get("maxVolumeCurrency") or ""),
                    max_volume_rate=_to_float(line.get("maxVolumeRate")),
                    total_change_7d=_to_float(spark.get("totalChange")),
                    sparkline=[float(x) for x in (spark.get("data") or []) if x is not None],
                    image_url=str(m.get("image") or ""),
                )
            )
    return items


class PoeNinjaFetcher:
    def __init__(
        self,
        db: MarketDatabase,
        transport: httpx.BaseTransport | None = None,
        max_workers: int = MAX_WORKERS,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.db = db
        self._transport = transport
        self._max_workers = max(1, max_workers)
        self._sleep = sleep

    def _request(self, client: httpx.Client, league: str, category: str) -> tuple[dict[str, Any] | None, str | None]:
        """GET one category with retry + exponential backoff on transient failures. Returns (payload, error)."""
        params = {"league": league, "type": category}
        err = f"{category}: unknown error"
        for attempt in range(MAX_ATTEMPTS):
            resp: httpx.Response | None = None
            try:
                resp = client.get(BASE_URL, params=params)
                if resp.status_code == 200:
                    return resp.json(), None
                err = f"{category}: HTTP {resp.status_code}"
                if resp.status_code not in RETRYABLE_STATUS:
                    return None, err
            except ValueError:  # bad JSON - retrying will not help
                return None, f"{category}: invalid JSON"
            except httpx.HTTPError as exc:  # network down, DNS, timeout ...
                err = f"{category}: {type(exc).__name__}"
            if attempt < MAX_ATTEMPTS - 1:
                self._sleep(_retry_delay(attempt, resp))
        return None, err

    def fetch_all(self, league: str = DEFAULT_LEAGUE, force_refresh: bool = False, cache_only: bool = False) -> MarketData:
        """cache_only=True: return whatever is cached (any age) instantly; only hits the network if nothing is cached."""
        # One DB round-trip for every category, with its age.
        cached = self.db.get_cached_many(league, EXCHANGE_CATEGORIES)
        now = time.time()
        raw: dict[str, dict[str, Any]] = {}
        to_fetch: list[str] = []
        for cat in EXCHANGE_CATEGORIES:
            entry = cached.get(cat)
            if entry is not None and (cache_only or (not force_refresh and now - entry[0] <= self.db.cache_ttl)):
                raw[cat] = entry[1]
            else:
                to_fetch.append(cat)

        errors: list[str] = []
        any_network = False
        if to_fetch:
            with httpx.Client(timeout=REQUEST_TIMEOUT, headers={"User-Agent": USER_AGENT},
                              transport=self._transport, follow_redirects=True) as client:
                workers = min(self._max_workers, len(to_fetch))
                with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="poe-ninja") as pool:
                    results = list(pool.map(lambda c: (c, *self._request(client, league, c)), to_fetch))
            fresh: dict[str, dict[str, Any]] = {}
            for cat, payload, err in results:
                if payload is not None:
                    fresh[cat] = payload
                    raw[cat] = payload
                    any_network = True
                else:
                    if err:
                        errors.append(err)
                    stale = cached.get(cat)  # fall back to stale cache of any age
                    if stale is not None:
                        raw[cat] = stale[1]
            if fresh:
                self.db.save_cache_many(league, fresh)

        # Keep a stable category order regardless of which categories came from cache vs network.
        raw = {
            cat: raw[cat] for cat in EXCHANGE_CATEGORIES
            if isinstance(raw.get(cat), dict) and raw[cat].get("lines")
        }
        rates = compute_rates(raw.get("Currency"))
        items = parse_items(raw, rates)

        if items and (any_network or self.db.last_snapshot_time(league) is None):
            self.db.save_snapshots(
                league,
                (
                    (it.category, it.item_id, it.name, it.primary_value_divine, it.exalt_value,
                     it.chaos_value, it.volume_divine, it.total_change_7d, it.sparkline)
                    for it in items
                ),
            )
        return MarketData(items=items, rates=rates, from_network=any_network, errors=errors)
