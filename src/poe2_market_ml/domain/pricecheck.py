"""Price check, Currency Exchange ratios and map lookup.

The live data the app fetches from poe.ninja is the Currency Exchange
overview only: currency, uncut gems, runes, soul cores, essences, omens,
fragments and similar stackable items. It has no prices for gear, and no
prices for maps or Waystones — those trade on the official trade site,
not the Currency Exchange. Nothing here invents a price: when an item
has no exchange price, the result says so plainly. The one exception
is a pasted Unique: uniques never trade on the exchange, so when a
poe2scout uniques price is supplied it is shown as a cross-check
(never as an exchange price, never feeding the stash value).
"""
from __future__ import annotations

from dataclasses import dataclass

from poe2_market_ml.data.fetcher import MarketItem
from poe2_market_ml.domain.planner import GOLD_FEE_NOTE
from poe2_market_ml.platform.clipboard_watch import ParsedItem, match_market_item

# Lines that are item metadata, not modifiers. Anything else in a
# section after the name section is shown as a noted line from the item.
_METADATA_PREFIXES = (
    "Item Level:", "Requires ", "Sockets:", "Quality:", "Level:", "Stack Size:",
    "Corrupted", "Unidentified", "Mirrored", "Note:", "Experience:",
    "Right click", "Shift click", "Place into", "Searing Exarch",
    "Eater of Worlds", "Implicits:", "Enchant", "Armour:", "Evasion:",
    "Energy Shield:", "Chance to Block:",
)

GEAR_RARITIES = frozenset({"Rare", "Unique", "Magic"})

MAP_NOTE = (
    "Waystones and maps are not traded on the Currency Exchange — "
    "poe.ninja exchange data has no map prices. Use the official trade site."
)

GEAR_NOTE = (
    "Gear has no Currency Exchange price. Only currency, gems, runes, "
    "cores, essences, omens and fragments are priced here. "
    "For gear use the official trade site."
)


def extract_modifiers(text: str) -> list[str]:
    """Return the modifier-looking lines from pasted item text.

    Item text is split into sections by "--------". The first section is
    the header (item class, rarity, name); later sections hold the
    modifiers, then metadata (item level, requirements, corrupted).
    Metadata lines are dropped; the rest are returned in order, at most
    12, de-duplicated. The lines are shown as written on the item — no
    per-modifier valuation is attempted, because the exchange data has
    no prices for individual modifiers.
    """
    if not text:
        return []
    sections = [s.strip() for s in text.replace("\r", "").split("--------")]
    out: list[str] = []
    for section in sections[1:]:
        for line in section.split("\n"):
            line = line.strip()
            if not line:
                continue
            if line.startswith(_METADATA_PREFIXES):
                continue
            if line in out:
                continue
            out.append(line)
            if len(out) >= 12:
                return out
    return out


@dataclass
class PriceCheckResult:
    item: MarketItem | None
    confidence: str  # "exact" | "fuzzy" | "none"
    confidence_note: str
    modifiers: list[str]
    is_map: bool
    # 0.9.0: poe2scout cross-check price in Ex for a unique with no
    # exchange price. None when there is no scout price either. The
    # scout price is never a poe.ninja price and never feeds the stash
    # value — it is shown as a cross-check only.
    scout_price_ex: float | None = None


def check_price(parsed: ParsedItem | None, items: list[MarketItem],
                scout_prices: dict[str, float] | None = None) -> PriceCheckResult:
    """Value a parsed item against live exchange prices, honestly.

    Exact: the matched name is one of the names from the item text.
    Fuzzy: only a close name match was found — the price may be for a
    different item, and the note says so. None: no exchange price.
    Uniques are never in the exchange data, so a Unique with no market
    match falls back to the poe2scout uniques cross-check when one is
    supplied: the scout price is returned in scout_price_ex, clearly
    labelled as a cross-check, never as an exchange price.
    """
    if parsed is None:
        return PriceCheckResult(None, "none", "That text does not look like a PoE item.", [], False)
    modifiers = extract_modifiers(parsed.raw)
    is_map = "waystone" in parsed.item_class.lower() or "map" in parsed.item_class.lower() \
        or "waystone" in parsed.name.lower()
    matched = match_market_item(parsed, items)
    if matched is None:
        if is_map:
            return PriceCheckResult(None, "none", MAP_NOTE, modifiers, True)
        if parsed.rarity in GEAR_RARITIES:
            if parsed.rarity == "Unique" and scout_prices:
                for name in parsed.lookup_names:
                    if name in scout_prices:
                        return PriceCheckResult(
                            None, "none",
                            "No Currency Exchange price — uniques do not trade "
                            "there. The poe2scout price below is a cross-check "
                            "only, not a poe.ninja price.",
                            modifiers, False, scout_price_ex=scout_prices[name])
            return PriceCheckResult(None, "none", GEAR_NOTE, modifiers, False)
        return PriceCheckResult(
            None, "none",
            "No exchange price for this item. Only currency, gems, runes, cores, "
            "essences, omens and fragments are priced here.",
            modifiers, False)
    exact = matched.name.lower() in [n.lower() for n in parsed.lookup_names]
    if exact:
        note = "Exact match — this price is for the item shown."
    else:
        note = (f"Close match only — priced as {matched.name}, which may not be "
                "the item shown. Check the name before trading on it.")
    return PriceCheckResult(matched, "exact" if exact else "fuzzy", note, modifiers, is_map)


@dataclass
class ExchangeRow:
    item_id: str
    name: str
    chaos_each: float
    ex_each: float
    divine_each: float
    volume_divine: float


def exchange_ratios(items: list[MarketItem], rates: dict[str, float]) -> tuple[dict[str, float], list[ExchangeRow]]:
    """Best currency exchange ratios from the live data, ranked by volume.

    Returns (anchors, rows). Anchors are the Divine/Exalted/Chaos rates
    from the Currency category; rows are every Currency item with what
    one unit costs in Chaos, Exalts and Divines. No rate is invented:
    every number comes from the fetched lines or the fetched anchors.
    """
    anchors = {
        "exalts_per_divine": rates.get("exalts_per_divine", 0.0),
        "chaos_per_divine": rates.get("chaos_per_divine", 0.0),
        "exalts_per_chaos": rates.get("exalts_per_chaos", 0.0),
    }
    rows = [
        ExchangeRow(it.item_id, it.name, it.chaos_value, it.exalt_value,
                    it.primary_value_divine, it.volume_divine)
        for it in items if it.category == "Currency" and it.exalt_value > 0
    ]
    rows.sort(key=lambda r: r.volume_divine, reverse=True)
    return anchors, rows


def search_maps(items: list[MarketItem], query: str) -> list[MarketItem]:
    """Search the fetched exchange items by name.

    This is the only map lookup the live data supports: fragments and
    boss keys (Simulacrum, Reliquary Keys, Fragments) are in the data
    and can be priced. Waystones and maps are not in the data at all —
    check_price() says so instead of returning a made-up price.
    """
    q = query.strip().lower()
    if not q:
        return []
    return [it for it in items if q in it.name.lower()]


EXCHANGE_GOLD_NOTE = GOLD_FEE_NOTE
