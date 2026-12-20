"""Keep-worthiness: which items are better kept than sold.

The Advisor ranks by value x liquidity x drop realism, so a core
currency item like Chaos Orb ranks #1 as a FAST SELL — it is valuable
and sells instantly. That is the right answer for turning drops into
Exalts, but it is the wrong answer for a player who needs the same
orbs for crafting and trading. This module adds that second view:
a curated list of items that are generally worth keeping, with the
reason in plain language. It is advice only — it never changes a
rank, a score, or the sell plan.

Matching is by display name (the names poe.ninja reports, which the
app already knows from ``drop_rules.json`` and the Suggest Keep
reserves), with the three anchor currency ids as a fallback. No
prices are invented here; the list is a fixed set of staple names.
"""
from __future__ import annotations

from poe2_market_ml.data.fetcher import MarketItem

# Core currency: the three orbs everything else is priced in, and the
# ones a player spends constantly on crafting and trading.
_CORE_CURRENCY = {
    "chaos orb",
    "exalted orb",
    "divine orb",
}

# Crafting staples: the currency and materials the app's own Suggest
# Keep reserves already protect, plus the other campaign currency
# names in drop_rules.json. Scroll of Wisdom is left out on purpose:
# it is spent as fast as it drops, so tagging every scroll KEEP
# would be noise, not advice.
_CRAFTING_STAPLES = {
    "orb of transmutation",
    "orb of augmentation",
    "orb of alchemy",
    "regal orb",
    "orb of chance",
    "vaal orb",
    "orb of annulment",
    "fracturing orb",
    "blacksmith's whetstone",
    "armourer's scrap",
    "artificer's orb",
    "gemcutter's prism",
    "glassblower's bauble",
    "arcanist's etcher",
    "lesser jeweller's orb",
    "greater jeweller's orb",
    "perfect jeweller's orb",
}

_KEEP_NAMES = _CORE_CURRENCY | _CRAFTING_STAPLES

# poe.ninja ids for the three anchors, as used by the app's tests and
# the rate anchors in the fetcher.
_KEEP_IDS = {"chaos", "exalted", "divine"}

KEEP_NOTE_CORE = "Worth keeping — core currency for crafting/trading, sell only the surplus"
KEEP_NOTE_STAPLE = "Worth keeping — crafting staple, sell only the surplus"


def _norm(name: str) -> str:
    return " ".join(name.strip().lower().split())


def keep_reason(item: MarketItem) -> str | None:
    """Plain-language reason an item is worth keeping, or None.

    Curated list only — an item the player has not marked Keep and
    that is not on the list gets no tag.
    """
    name = _norm(item.name)
    if name in _CORE_CURRENCY or item.item_id in _KEEP_IDS:
        return KEEP_NOTE_CORE
    if name in _CRAFTING_STAPLES:
        return KEEP_NOTE_STAPLE
    return None


def is_keep_worthy(item: MarketItem) -> bool:
    return keep_reason(item) is not None


def keep_note(item: MarketItem, stash_keep_qty: int = 0) -> str | None:
    """The note shown in the Advisor. A stash Keep amount, when the
    player has set one, is stated first — that is their own choice,
    and it outranks the curated list.
    """
    if stash_keep_qty > 0:
        return f"Kept in your stash ({stash_keep_qty}) — sell only the surplus"
    return keep_reason(item)
