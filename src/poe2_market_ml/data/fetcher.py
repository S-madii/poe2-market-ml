"""poe.ninja PoE 2 Currency Exchange client."""
from __future__ import annotations

import logging
import os
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from functools import cached_property
from typing import Any, Callable

import httpx

from poe2_market_ml.certs import ensure_bundled_ca_bundle
from poe2_market_ml.config import DEFAULT_LEAGUE
from poe2_market_ml.data.storage import MarketDatabase

log = logging.getLogger("poe2_market_ml.fetcher")

BASE_URL = "https://poe.ninja/poe2/api/economy/exchange/current/overview"
USER_AGENT = "poe2-market-ml/0.3 (personal desktop tool)"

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
    # Validity signals (new in 0.3.0): never silently price from stale rates.
    rates_from_fallback: bool = False
    rates_live: bool = False  # both Exalted + Chaos anchor lines were found
    dropped: int = 0  # malformed lines/items skipped during parsing
    category_ages: dict[str, int] = field(default_factory=dict)  # category -> fetched_at

    @cached_property
    def by_id(self) -> dict[str, MarketItem]:
        """Built once and reused (callers look items up by id very frequently)."""
        return {it.item_id: it for it in self.items}


def _to_float(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _proxy_from_env() -> str | None:
    return os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or None


def _http_client(transport: httpx.BaseTransport | None = None,
                 force_ipv4: bool = False) -> httpx.Client:
    """Build the httpx client with two environment fixes.

    1. httpx's own environment-proxy parsing chokes on bracketed IPv6
       entries in NO_PROXY (e.g. ``[::1]``) with ``InvalidURL: Invalid
       port: ':1]'``. We read the proxy URL ourselves and pass
       ``trust_env=False`` so httpx never parses NO_PROXY.
    2. Verification uses the system CA store (``ssl.create_default_context``)
       instead of certifi, so corporate / egress proxies whose CA is
       installed system-wide are trusted, as they are by curl and browsers.

    3. The Linux release is built on Ubuntu, so the bundled OpenSSL
       looks for Ubuntu's CA cert path and TLS fails on other distros
       (Arch: SSLCertVerificationError on every request). Before
       building the client, point SSL_CERT_FILE at the certifi bundle
       shipped inside the app — unless the user set their own — so
       this covers the collector and any other entry point, not just
       the GUI startup in main.py.

    force_ipv4 binds the socket to 0.0.0.0, so DNS answers are only
    used over IPv4. It is the fallback for machines where poe.ninja
    resolves to IPv6 addresses but the IPv6 route is broken (curl's
    happy-eyeballs masks that; httpx does not). A configured proxy is
    passed to the transport, so the fallback still goes through it —
    local_address then applies to the connection to the proxy, and
    the proxy resolves poe.ninja itself.
    """
    ensure_bundled_ca_bundle()
    if transport is not None and not force_ipv4:
        # Tests / offline use: a mock transport must see the real request,
        # not a proxy-wrapped one.
        return httpx.Client(
            timeout=REQUEST_TIMEOUT,
            headers={"User-Agent": USER_AGENT},
            transport=transport,
            follow_redirects=True,
        )
    if force_ipv4:
        if transport is None:
            transport = httpx.HTTPTransport(
                local_address="0.0.0.0",
                verify=ssl.create_default_context(),
                proxy=_proxy_from_env(),
                trust_env=False,
            )
        return httpx.Client(
            timeout=REQUEST_TIMEOUT,
            headers={"User-Agent": USER_AGENT},
            transport=transport,
            follow_redirects=True,
            trust_env=False,
        )
    return httpx.Client(
        timeout=REQUEST_TIMEOUT,
        headers={"User-Agent": USER_AGENT},
        transport=transport,
        follow_redirects=True,
        proxy=_proxy_from_env(),
        trust_env=False,
        verify=ssl.create_default_context(),
    )


def _describe_error(exc: BaseException) -> str:
    """Full exception detail for the log: type, message, cause chain.

    The user-facing error stays short ("Currency: ConnectError"), but
    that alone is not diagnosable — the log needs the errno / DNS /
    TLS detail underneath it."""
    parts = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        parts.append(f"{type(current).__name__}: {current}")
        current = current.__cause__ or current.__context__
    return " <- ".join(parts)


def _retry_delay(attempt: int, resp: httpx.Response | None) -> float:
    if resp is not None:
        retry_after = resp.headers.get("Retry-After")
        if retry_after:
            try:
                return min(MAX_RETRY_AFTER_SECONDS, max(0.0, float(retry_after)))
            except ValueError:
                # HTTP-date form, e.g. "Wed, 21 Oct 2015 07:28:00 GMT".
                try:
                    when = parsedate_to_datetime(retry_after)
                    if when is not None:
                        if when.tzinfo is None:
                            when = when.replace(tzinfo=timezone.utc)
                        delay = (when - datetime.now(timezone.utc)).total_seconds()
                        return min(MAX_RETRY_AFTER_SECONDS, max(0.0, delay))
                except (TypeError, ValueError, OverflowError):
                    pass
    return BACKOFF_BASE_SECONDS * (2 ** attempt)


def validate_payload(category: str, payload: Any) -> dict[str, Any] | None:
    """Return a usable payload, or None (with a log line) if it is malformed.

    poe.ninja can change shape without warning; one bad category must not
    lose the whole refresh, and must never crash the app on import of a line.
    """
    if not isinstance(payload, dict):
        log.warning("%s: payload is %s, not an object — skipping", category, type(payload).__name__)
        return None
    lines = payload.get("lines")
    items = payload.get("items")
    if lines is not None and not isinstance(lines, list):
        log.warning("%s: 'lines' is not a list — skipping category", category)
        return None
    if items is not None and not isinstance(items, list):
        log.warning("%s: 'items' is not a list — skipping category", category)
        return None
    return payload


def compute_rates(currency_payload: dict[str, Any] | None) -> tuple[dict[str, float], bool, bool]:
    """Return (rates, rates_from_fallback, rates_live).

    rates_live is True only when both anchor lines (Exalted + Chaos) were
    found with a positive Divine price. Otherwise the hard-coded fallbacks
    are used and the caller must say so in the UI.
    """
    exalt_div, chaos_div = FALLBACK_EXALT_DIV, FALLBACK_CHAOS_DIV
    found_ex = found_ch = False
    lines = (currency_payload or {}).get("lines") or []
    if not isinstance(lines, list):
        lines = []
    for line in lines:
        if not isinstance(line, dict):
            continue
        pv = _to_float(line.get("primaryValue"))
        if pv <= 0:
            continue
        if line.get("id") == "exalted":
            exalt_div, found_ex = pv, True
        elif line.get("id") == "chaos":
            chaos_div, found_ch = pv, True
    rates = {
        "exalt_div": exalt_div,
        "chaos_div": chaos_div,
        "exalts_per_divine": 1.0 / exalt_div,
        "chaos_per_divine": 1.0 / chaos_div,
        "exalts_per_chaos": chaos_div / exalt_div,
    }
    return rates, not (found_ex and found_ch), (found_ex and found_ch)


def parse_items(raw: dict[str, dict[str, Any]], rates: dict[str, float]) -> tuple[list[MarketItem], int]:
    """Parse validated payloads. Returns (items, dropped_count).

    Malformed lines are skipped and counted, never raised: a single bad
    line must not lose the whole category. A display name that had to be
    guessed from the id is logged — it can mismatch stash/watchlist lookups.
    """
    exalt_div, chaos_div = rates["exalt_div"], rates["chaos_div"]
    items: list[MarketItem] = []
    dropped = 0
    for cat, payload in raw.items():
        if not isinstance(payload, dict):
            dropped += 1
            continue
        meta = {m["id"]: m for m in (payload.get("items") or []) if isinstance(m, dict) and "id" in m}
        lines = payload.get("lines") or []
        if not isinstance(lines, list):
            dropped += 1
            continue
        for line in lines:
            if not isinstance(line, dict):
                dropped += 1
                continue
            iid = line.get("id")
            pv = _to_float(line.get("primaryValue"))
            if not iid or pv <= 0:
                dropped += 1
                continue
            spark = line.get("sparkline") or {}
            if not isinstance(spark, dict):
                spark = {}
            spark_data: list[float] = []
            for x in spark.get("data") or []:
                try:
                    spark_data.append(float(x))
                except (TypeError, ValueError):
                    # A single bad spark point is not a dropped line: the
                    # item itself is kept, only that point is skipped.
                    log.debug("%s: skipping non-numeric spark point %r", cat, x)
            m = meta.get(iid, {})
            name = m.get("name")
            if not name:
                name = iid.replace("-", " ").title()
                log.info("%s: no display name for %s, guessed %r", cat, iid, name)
            items.append(
                MarketItem(
                    item_id=iid,
                    name=name,
                    category=cat,
                    primary_value_divine=pv,
                    exalt_value=pv / exalt_div,
                    chaos_value=pv / chaos_div,
                    volume_divine=_to_float(line.get("volumePrimaryValue")),
                    max_volume_currency=str(line.get("maxVolumeCurrency") or ""),
                    max_volume_rate=_to_float(line.get("maxVolumeRate")),
                    total_change_7d=_to_float(spark.get("totalChange")),
                    sparkline=spark_data,
                    image_url=str(m.get("image") or ""),
                )
            )
    return items, dropped


class PoeNinjaFetcher:
    def __init__(
        self,
        db: MarketDatabase,
        transport: httpx.BaseTransport | None = None,
        max_workers: int = MAX_WORKERS,
        sleep: Callable[[float], None] = time.sleep,
        ipv4_transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.db = db
        self._transport = transport
        self._ipv4_transport = ipv4_transport
        self._max_workers = max(1, max_workers)
        self._sleep = sleep

    def _can_ipv4_fallback(self) -> bool:
        # Production (no injected transport) builds a real IPv4
        # transport on demand. Tests inject ipv4_transport to observe
        # the fallback; a mock primary transport with no IPv4 mock
        # must never fall back to the real network.
        return self._ipv4_transport is not None or self._transport is None

    def _request(self, client: httpx.Client, league: str, category: str) -> tuple[dict[str, Any] | None, str | None]:
        """GET one category with retry + exponential backoff on transient failures. Returns (payload, error).

        A connect-phase failure (ConnectError / ConnectTimeout) gets
        one retry over forced IPv4 before the normal retries run out:
        poe.ninja can resolve to IPv6-only answers on a machine whose
        IPv6 route is broken, and then every category fails the same
        way while curl (happy-eyeballs) works. HTTP error responses
        do not trigger the fallback — the connection clearly worked.
        """
        params = {"league": league, "type": category}
        err = f"{category}: unknown error"
        tried_ipv4 = False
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
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                err = f"{category}: {type(exc).__name__}"
                log.warning("fetch failed: %s (attempt %d/%d): %s",
                            category, attempt + 1, MAX_ATTEMPTS, _describe_error(exc))
                if not tried_ipv4 and self._can_ipv4_fallback():
                    tried_ipv4 = True
                    payload, ipv4_err, give_up = self._request_ipv4(league, category)
                    if payload is not None:
                        return payload, None
                    if ipv4_err:
                        err = ipv4_err
                    if give_up:
                        return None, err
            except httpx.HTTPError as exc:  # network down, DNS, timeout ...
                err = f"{category}: {type(exc).__name__}"
                log.warning("fetch failed: %s (attempt %d/%d): %s",
                            category, attempt + 1, MAX_ATTEMPTS, _describe_error(exc))
            if attempt < MAX_ATTEMPTS - 1:
                self._sleep(_retry_delay(attempt, resp))
        return None, err

    def _request_ipv4(self, league: str, category: str) -> tuple[dict[str, Any] | None, str | None, bool]:
        """One GET over forced IPv4. Returns (payload, error, give_up).

        give_up is True when IPv4 also fails to connect — retrying the
        original route after that only burns the connect timeout
        again. A retryable HTTP status over IPv4 is not give_up: the
        normal retry loop continues."""
        params = {"league": league, "type": category}
        try:
            with _http_client(self._ipv4_transport, force_ipv4=True) as client:
                resp = client.get(BASE_URL, params=params)
        except ValueError:
            return None, f"{category}: invalid JSON", True
        except httpx.HTTPError as exc:
            log.warning("fetch failed over IPv4: %s: %s", category, _describe_error(exc))
            return None, f"{category}: {type(exc).__name__}", True
        if resp.status_code == 200:
            try:
                return resp.json(), None, False
            except ValueError:
                return None, f"{category}: invalid JSON", True
        err = f"{category}: HTTP {resp.status_code}"
        return None, err, resp.status_code not in RETRYABLE_STATUS

    def fetch_all(self, league: str = DEFAULT_LEAGUE, force_refresh: bool = False, cache_only: bool = False) -> MarketData:
        """cache_only=True: return whatever is cached (any age) instantly; only hits the network if nothing is cached."""
        from poe2_market_ml.config import validate_league

        league = validate_league(league)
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
            with _http_client(self._transport) as client:
                workers = min(self._max_workers, len(to_fetch))
                with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="poe-ninja") as pool:
                    results = list(pool.map(lambda c: (c, *self._request(client, league, c)), to_fetch))
            fresh: dict[str, dict[str, Any]] = {}
            for cat, payload, err in results:
                if payload is not None:
                    valid = validate_payload(cat, payload)
                    if valid is None:
                        errors.append(f"{cat}: unexpected response shape from poe.ninja")
                        stale = cached.get(cat)
                        if stale is not None:
                            raw[cat] = stale[1]
                        continue
                    if not valid.get("lines"):
                        # A poe.ninja blip that returns an empty category must
                        # not overwrite the good cache with nothing (that
                        # turned the next load into 0 items with no fallback).
                        # Keep the stale cache in raw; do not save this one.
                        log.info("%s: poe.ninja returned no lines — keeping cached data", cat)
                        stale = cached.get(cat)
                        if stale is not None:
                            raw[cat] = stale[1]
                        continue
                    fresh[cat] = valid
                    raw[cat] = valid
                    any_network = True
                else:
                    if err:
                        errors.append(err)
                        log.warning("fetch failed: %s", err)
                    stale = cached.get(cat)  # fall back to stale cache of any age
                    if stale is not None:
                        raw[cat] = stale[1]
            if fresh:
                self.db.save_cache_many(league, fresh)

        # Validate cached payloads too (a corrupt cache row must not crash us),
        # and keep a stable category order regardless of cache vs network.
        category_ages: dict[str, int] = {}
        clean_raw: dict[str, dict[str, Any]] = {}
        for cat in EXCHANGE_CATEGORIES:
            entry = cached.get(cat)
            if entry is not None:
                category_ages[cat] = entry[0]
            payload = raw.get(cat)
            valid = validate_payload(cat, payload) if payload is not None else None
            if valid is None:
                if payload is not None:
                    errors.append(f"{cat}: cached data is malformed, skipped")
                continue
            if not valid.get("lines"):
                # Empty-but-valid category: nothing to price, not an error.
                continue
            clean_raw[cat] = valid
        raw = clean_raw
        rates, rates_from_fallback, rates_live = compute_rates(raw.get("Currency"))
        if rates_from_fallback:
            log.warning("Currency anchors missing — pricing with fallback Ex/Chaos rates")
            errors.append("Currency: live Exalted/Chaos rates unavailable, using fallback rates")
        items, dropped = parse_items(raw, rates)
        if dropped:
            log.info("dropped %d malformed lines/items during parsing", dropped)

        if items and (any_network or self.db.last_snapshot_time(league) is None):
            self.db.save_snapshots(
                league,
                (
                    (it.category, it.item_id, it.name, it.primary_value_divine, it.exalt_value,
                     it.chaos_value, it.volume_divine, it.total_change_7d, it.sparkline)
                    for it in items
                ),
            )
        return MarketData(
            items=items,
            rates=rates,
            from_network=any_network,
            errors=errors,
            rates_from_fallback=rates_from_fallback,
            rates_live=rates_live,
            dropped=dropped,
            category_ages=category_ages,
        )
