"""poe.ninja PoE 2 Currency Exchange client."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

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

    @property
    def by_id(self) -> dict[str, MarketItem]:
        return {it.item_id: it for it in self.items}


class PoeNinjaFetcher:
    def __init__(self, db: MarketDatabase) -> None:
        self.db = db

    def _fetch_category(self, client: httpx.Client, league: str, category: str, force: bool,
                        cache_only: bool = False) -> tuple[dict[str, Any] | None, bool, str | None]:
        """Returns (payload, came_from_network, error)."""
        if cache_only:
            stale = self.db.get_cached(league, category, max_age_seconds=10**9)
            if stale is not None:
                return stale, False, None
        if not force:
            cached = self.db.get_cached(league, category)
            if cached is not None:
                return cached, False, None
        url = f"{BASE_URL}?{urlencode({'league': league, 'type': category})}"
        try:
            resp = client.get(url)
            if resp.status_code == 200:
                data = resp.json()
                self.db.save_cache(league, category, data)
                return data, True, None
            err = f"{category}: HTTP {resp.status_code}"
        except Exception as exc:  # network down, DNS, timeout ...
            err = f"{category}: {type(exc).__name__}"
        stale = self.db.get_cached(league, category, max_age_seconds=10**9)
        return stale, False, err

    def fetch_all(self, league: str = DEFAULT_LEAGUE, force_refresh: bool = False, cache_only: bool = False) -> MarketData:
        """cache_only=True: return whatever is cached (any age) instantly; only hits the network if nothing is cached."""
        raw: dict[str, dict[str, Any]] = {}
        errors: list[str] = []
        any_network = False
        with httpx.Client(timeout=12.0, headers={"User-Agent": USER_AGENT}) as client:
            for cat in EXCHANGE_CATEGORIES:
                payload, net, err = self._fetch_category(client, league, cat, force_refresh, cache_only)
                if err:
                    errors.append(err)
                if payload and payload.get("lines"):
                    raw[cat] = payload
                if net:
                    any_network = True
                    time.sleep(0.2)  # be gentle with poe.ninja

        exalt_div, chaos_div = 0.004, 0.048
        for line in raw.get("Currency", {}).get("lines", []):
            pv = float(line.get("primaryValue") or 0)
            if line.get("id") == "exalted" and pv > 0:
                exalt_div = pv
            elif line.get("id") == "chaos" and pv > 0:
                chaos_div = pv
        rates = {
            "exalt_div": exalt_div,
            "chaos_div": chaos_div,
            "exalts_per_divine": 1.0 / exalt_div,
            "chaos_per_divine": 1.0 / chaos_div,
            "exalts_per_chaos": chaos_div / exalt_div,
        }

        items: list[MarketItem] = []
        for cat, payload in raw.items():
            meta = {m["id"]: m for m in payload.get("items", []) if "id" in m}
            for line in payload.get("lines", []):
                iid = line.get("id")
                pv = float(line.get("primaryValue") or 0)
                if not iid or pv <= 0:
                    continue
                spark = line.get("sparkline") or {}
                m = meta.get(iid, {})
                items.append(
                    MarketItem(
                        item_id=iid,
                        name=m.get("name", iid.replace("-", " ").title()),
                        category=cat,
                        primary_value_divine=pv,
                        exalt_value=pv / exalt_div,
                        chaos_value=pv / chaos_div,
                        volume_divine=float(line.get("volumePrimaryValue") or 0),
                        max_volume_currency=str(line.get("maxVolumeCurrency") or ""),
                        max_volume_rate=float(line.get("maxVolumeRate") or 0),
                        total_change_7d=float(spark.get("totalChange") or 0),
                        sparkline=[float(x) for x in (spark.get("data") or []) if x is not None],
                        image_url=str(m.get("image") or ""),
                    )
                )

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
