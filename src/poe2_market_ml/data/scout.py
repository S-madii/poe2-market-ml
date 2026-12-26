"""poe2scout cross-check — a second price source, read-only.

Shape verified live 2026-12-20 (the old /Currencies/ByCategory path
without a league 404s now):
  GET https://api.poe2scout.com/poe2/Leagues
    -> [{Value, ShortName, IsCurrent, DivinePrice, ...}]
  GET https://api.poe2scout.com/poe2/Leagues/{short}/Currencies/ByCategory
      ?Category=currency&Page=1&PerPage=250
    -> {CurrentPage, Pages, Total, Items: [{ApiId, Text, CurrentPrice,
        CurrentQuantity, PriceLogs: [{Price, Time, Quantity}]}]}

CurrentPrice is in Exalted Orbs (Mirror of Kalandra: 422,620 Ex on
2026-12-20, which matches ~1,333 Divine at 317 Ex each). Currency is
fetched from /Currencies/ByCategory with Category=currency, paged the
same way; uniques from /Uniques/ByCategory, one call per category:
  GET https://api.poe2scout.com/poe2/Leagues/{short}/Uniques/ByCategory
      ?Category=weapon&Page=1&PerPage=250&referenceCurrency=chaos
    -> same {CurrentPage, Pages, Total, Items: [...]} shape.
The uniques categories are weapon, armour, accessory, jewel, flask,
map and sanctum — verified live 2026-12-26 (122, 249, 96, 14, 19, 10
and 5 items; Category=uniques returns zero rows). Unique items carry
Text ("Polcirkeln Sapphire Ring"), Name ("Polcirkeln") and
CurrentPrice, same as currency rows.

Uniques are fetched with referenceCurrency=chaos, not the default
Exalted unit: the default clamps every price below 1 Ex to exactly 1
(57 of 96 accessory uniques read as 1), so cheap uniques would all
look identical. In Chaos the prices are real — Polcirkeln 0.063 Chaos,
matching the ~0.07 Chaos trade-site floor. fetch_uniques() therefore
returns prices in Chaos; the caller converts to Ex with the Chaos Orb
price from the currency page. Each category is cached separately
("scout:uniques:weapon", ...).

poe.ninja stays the single source of truth. A poe2scout failure (down,
bad shape, no price for an item) never blocks a load and never changes
a price — the caller shows "unavailable" and moves on. Results are
cached in api_cache for 20 minutes like the poe.ninja fetcher.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable

import httpx

from poe2_market_ml.data.fetcher import _http_client
from poe2_market_ml.data.storage import MarketDatabase

log = logging.getLogger("poe2_market_ml.scout")

BASE_URL = "https://api.poe2scout.com/poe2"
CACHE_CATEGORY = "scout:currency"
UNIQUES_CACHE_CATEGORY = "scout:uniques"
LEAGUES_CATEGORY = "scout:leagues"
# Uniques categories, verified live 2026-12-26. Category=uniques (and
# "unique") returns zero rows; each of these returns real items.
UNIQUE_CATEGORIES = ("weapon", "armour", "accessory", "jewel", "flask", "map", "sanctum")
MAX_PAGES = 20
PER_PAGE = 250


def parse_leagues(payload: Any) -> dict[str, str]:
    """{full league name: short name} from the /Leagues response."""
    out: dict[str, str] = {}
    if not isinstance(payload, list):
        return out
    for row in payload:
        if not isinstance(row, dict):
            continue
        value, short = row.get("Value"), row.get("ShortName")
        if value and short:
            out[str(value)] = str(short)
    return out


def parse_currency_page(payload: Any) -> tuple[dict[str, float], int]:
    """({item name: price in Ex}, total pages) from one ByCategory page.
    Rows without a name or a positive price are skipped, never raised."""
    prices: dict[str, float] = {}
    if not isinstance(payload, dict):
        return prices, 0
    pages = 0
    try:
        pages = int(payload.get("Pages") or 0)
    except (TypeError, ValueError):
        pages = 0
    items = payload.get("Items")
    if not isinstance(items, list):
        return prices, pages
    for row in items:
        if not isinstance(row, dict):
            continue
        name = row.get("Text")
        try:
            price = float(row.get("CurrentPrice"))
        except (TypeError, ValueError):
            continue
        if name and price > 0:
            prices[str(name)] = price
    return prices, pages


def parse_uniques_page(payload: Any) -> tuple[dict[str, float], int]:
    """({item name: price}, total pages) from one Uniques page.

    Same item shape as currency pages, but a unique has two usable
    names: Text ("Polcirkeln Sapphire Ring") and Name ("Polcirkeln").
    Both are keyed to the same price so callers can look a unique up
    either way. Prices are in whatever reference currency the fetch
    asked for — Chaos for uniques, see fetch_uniques(). Rows without
    a name or a positive price are skipped, never raised."""
    prices: dict[str, float] = {}
    if not isinstance(payload, dict):
        return prices, 0
    pages = 0
    try:
        pages = int(payload.get("Pages") or 0)
    except (TypeError, ValueError):
        pages = 0
    items = payload.get("Items")
    if not isinstance(items, list):
        return prices, pages
    for row in items:
        if not isinstance(row, dict):
            continue
        try:
            price = float(row.get("CurrentPrice"))
        except (TypeError, ValueError):
            continue
        if price <= 0:
            continue
        for key in (row.get("Text"), row.get("Name")):
            if key:
                prices[str(key)] = price
    return prices, pages


class Poe2ScoutClient:
    def __init__(self, db: MarketDatabase, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.db = db
        self._transport = transport
        self._sleep = sleep

    def _get(self, client: httpx.Client, path: str, params: dict) -> Any | None:
        for attempt in range(2):
            try:
                resp = client.get(f"{BASE_URL}{path}", params=params)
                if resp.status_code == 200:
                    return resp.json()
                log.warning("poe2scout %s: HTTP %s", path, resp.status_code)
                return None
            except ValueError:
                log.warning("poe2scout %s: invalid JSON", path)
                return None
            except httpx.HTTPError as exc:
                log.warning("poe2scout %s: %s", path, type(exc).__name__)
                if attempt == 0:
                    self._sleep(1.0)
        return None

    def league_short_name(self, league: str) -> str | None:
        """Short name (e.g. "conquerors") for a full league name, cached."""
        cached = self.db.get_cached(league, LEAGUES_CATEGORY)
        if cached is not None:
            return parse_leagues(cached.get("leagues")).get(league)
        with _http_client(self._transport) as client:
            payload = self._get(client, "/Leagues", {})
        if payload is None:
            return None
        self.db.save_cache(league, LEAGUES_CATEGORY, {"leagues": payload})
        return parse_leagues(payload).get(league)

    def _fetch_category(self, league: str, category: str, endpoint: str,
                        cache_category: str,
                        reference_currency: str | None = None,
                        parser: Callable[[Any], tuple[dict[str, float], int]] = parse_currency_page,
                        ) -> dict[str, float]:
        """{item name: price} for one ByCategory endpoint.
        Returns {} when poe2scout is unreachable or the league is unknown
        — the caller treats that as "unavailable", not as zero prices.
        Prices are in Ex unless reference_currency says otherwise; the
        cached rows keep Name as well as Text so a unique stays findable
        by either name after a cache round-trip."""
        cached = self.db.get_cached(league, cache_category)
        if cached is not None:
            prices, _ = parser(cached)
            if prices:
                return prices
        short = self.league_short_name(league)
        if not short:
            log.warning("poe2scout: no short name for league %r", league)
            return {}
        prices: dict[str, float] = {}
        params: dict[str, Any] = {"Category": category, "Page": 1, "PerPage": PER_PAGE}
        if reference_currency:
            params["referenceCurrency"] = reference_currency
        with _http_client(self._transport) as client:
            first = self._get(client, f"/Leagues/{short}/{endpoint}/ByCategory", params)
            if first is None:
                return {}
            page_prices, pages = parser(first)
            prices.update(page_prices)
            for page in range(2, min(pages, MAX_PAGES) + 1):
                payload = self._get(client, f"/Leagues/{short}/{endpoint}/ByCategory",
                                    {**params, "Page": page})
                if payload is None:
                    break
                page_prices, _ = parser(payload)
                prices.update(page_prices)
        if prices:
            self.db.save_cache(league, cache_category,
                               {"Items": [{"Text": n, "CurrentPrice": p} for n, p in prices.items()],
                                "Pages": 1})
        return prices

    def fetch_currency(self, league: str, category: str = "currency") -> dict[str, float]:
        """{item name: price in Ex} for one poe2scout currency category.
        Returns {} when poe2scout is unreachable or the league is unknown
        — the caller treats that as "unavailable", not as zero prices."""
        return self._fetch_category(league, category, "Currencies", CACHE_CATEGORY)

    def fetch_uniques(self, league: str) -> dict[str, float]:
        """{unique name: price in Chaos} for all poe2scout uniques categories.

        Prices are in Chaos, not Ex: the default Ex unit clamps every
        price below 1 Ex to exactly 1, which would make every cheap
        unique read as 1 Ex. The caller converts to Ex with the Chaos
        Orb price from the currency page. Each of the seven categories
        is fetched and cached separately under "scout:uniques:<category>".
        Returns {} when poe2scout is unreachable or the league is unknown."""
        prices: dict[str, float] = {}
        for category in UNIQUE_CATEGORIES:
            prices.update(self._fetch_category(
                league, category, "Uniques", f"{UNIQUES_CACHE_CATEGORY}:{category}",
                reference_currency="chaos", parser=parse_uniques_page))
        return prices
