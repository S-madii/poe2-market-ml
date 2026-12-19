"""
Act / level -> realistic drop availability (ESTIMATES, hand-tuned, not datamined).

Two signals are combined:
  1. Rules per category (which tier of an item can drop in which level range).
  2. A price-rarity proxy: very expensive items are rare by definition, so their
     weight decays when they cost far more than what a character at that stage
     realistically finds.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from poe2_market_ml.data.fetcher import MarketItem

ACTS: dict[str, tuple[int, int]] = {
    "Act 1 (Lv 1–16)": (1, 16),
    "Act 2 (Lv 17–32)": (17, 32),
    "Act 3 (Lv 33–45)": (33, 45),
    "Act 4 (Lv 46–54)": (46, 54),
    "Interludes (Lv 55–64)": (55, 64),
    "Early Maps (Lv 65–74)": (65, 74),
    "Endgame Maps (Lv 75+)": (75, 100),
}

# Rough "typical valuable drop" ceiling (in Exalts) per stage, used for the rarity proxy
STAGE_VALUE_CAP = {
    "Act 1 (Lv 1–16)": 4.0,
    "Act 2 (Lv 17–32)": 8.0,
    "Act 3 (Lv 33–45)": 15.0,
    "Act 4 (Lv 46–54)": 30.0,
    "Interludes (Lv 55–64)": 60.0,
    "Early Maps (Lv 65–74)": 250.0,
    "Endgame Maps (Lv 75+)": 1e9,
}

CAMPAIGN_CURRENCY = {
    # name fragment: (min level, weight, hint)
    "scroll of wisdom": (1, 1.0, "Everywhere"),
    "transmutation": (1, 1.25, "Common drop / shards"),
    "augmentation": (1, 1.2, "Common drop"),
    "armourer's scrap": (1, 1.2, "Common drop / salvage armour with quality"),
    "blacksmith's whetstone": (1, 1.2, "Common drop / salvage weapons with quality"),
    "artificer's": (1, 1.15, "Drop / salvage socketed items"),
    "glassblower's bauble": (5, 1.0, "Drop / salvage flasks with quality"),
    "orb of alchemy": (8, 1.1, "Drop (Act 1+)"),
    "regal": (8, 1.05, "Drop / Regal shards"),
    "chance": (8, 1.0, "Chance shards from disenchanting uniques"),
    "lesser jeweller's orb": (10, 1.0, "Drop (Act 1+)"),
    "exalted orb": (12, 1.1, "Drop (Act 1+)"),
    "vaal orb": (15, 1.0, "Drop (Act 2+)"),
    "gemcutter's prism": (15, 0.95, "Drop / salvage gems with quality"),
    "arcanist's etcher": (15, 0.95, "Drop / salvage with quality"),
    "chaos orb": (20, 1.05, "Drop (Act 2+)"),
    "greater jeweller's orb": (40, 0.6, "Rare drop (Act 3+)"),
    "divine orb": (45, 0.2, "Rare drop (Act 3+)"),
    "orb of annulment": (40, 0.35, "Rare drop (Act 3+)"),
}

ENDGAME_ESSENCES = ("hysteria", "horror", "delirium", "insanity", "abyss")
STANDARD_RUNE = re.compile(r"^(Lesser |Greater |Perfect )?[A-Z][a-z]+ Rune$")


@dataclass
class DropProfile:
    min_level: int
    farm_weight: float
    source_hint: str


def _level_in_name(name: str) -> int | None:
    m = re.search(r"Level\s+(\d+)", name, re.IGNORECASE)
    return int(m.group(1)) if m else None


def classify(item: MarketItem) -> tuple[int, int, float, str]:
    """(min_level, max_useful_level, base_weight, hint)"""
    name, low, cat = item.name, item.name.lower(), item.category

    if cat == "UncutGems":
        lvl = _level_in_name(name) or 1
        if "support" in low:
            tiers = {1: (1, 40, 1.3), 2: (14, 55, 1.2), 3: (28, 70, 1.1), 4: (44, 100, 0.9), 5: (60, 100, 0.7)}
            mn, mx, w = tiers.get(lvl, (1, 100, 0.8))
            return mn, mx, w, f"Uncut Support (tier {lvl}) zone drops from ~Lv {mn}"
        mn = max(1, int(lvl * 3.2) - 3)
        return mn, min(100, mn + 22), 1.2 if lvl <= 16 else 0.6, f"Uncut gem drops from ~area Lv {mn}"

    if cat == "Currency":
        for frag, (mn, w, hint) in CAMPAIGN_CURRENCY.items():
            if frag in low:
                if low.startswith(("greater ", "perfect ")) and "jeweller" not in low:
                    return 65, 100, 0.4, "Endgame tier of " + hint.lower()
                return mn, 100, w, hint
        if "shard" in low:
            return 1, 100, 1.2, "Shards from salvaging / vendoring"
        if "mirror" in low or "hinekora" in low:
            return 75, 100, 0.03, "Ultra-rare endgame jackpot"
        return 65, 100, 0.35, "Endgame-only currency"

    if cat == "SoulCores":
        if low.startswith("soul core of"):
            return 38, 100, 0.8, "Trial of Chaos / Act 3+ Vaal content"
        return 65, 100, 0.3, "Endgame Soul Core"

    if cat == "Runes":
        if not STANDARD_RUNE.match(name):
            return 65, 100, 0.3, "Special / named rune (endgame)"
        if low.startswith("lesser"):
            return 1, 55, 1.2, "Common campaign drop"
        if low.startswith("greater"):
            return 45, 100, 0.85, "Act 4+ drop or Dannig rune exchange"
        if low.startswith("perfect"):
            return 65, 100, 0.5, "Endgame drop"
        return 25, 80, 1.05, "Act 2+ drop"

    if cat == "Forgemarks":
        if any(k in low for k in ("crimson", "scarlet", "vermilion", "copper")):
            return 18, 70, 1.0, "Campaign Forgemark (item level <= 64)"
        return 65, 100, 0.6, "Endgame Forgemark / Bloodmark"

    if cat == "Essences":
        if any(k in low for k in ENDGAME_ESSENCES):
            return 70, 100, 0.3, "Corrupted / endgame essence"
        if low.startswith("lesser"):
            return 10, 60, 1.1, "Essence monoliths (Act 1+)"
        if low.startswith(("greater", "perfect")):
            return 65, 100, 0.6, "Endgame essence"
        return 35, 100, 0.9, "Essence monoliths (Act 3+)"

    if cat == "Expedition":
        if "logbook" in low or "perfect" in low or "void" in low:
            return 65, 100, 0.4, "Endgame Expedition"
        return 46, 100, 0.8, "Expedition encounters (Act 4+)"

    return 65, 100, 0.6, f"Endgame {cat} content"


def evaluate_for_stage(item: MarketItem, act_label: str, player_level: int) -> DropProfile:
    act_min, act_max = ACTS.get(act_label, (1, 100))
    level = max(player_level, act_min)
    mn, mx, w, hint = classify(item)

    if level + 3 < mn:
        return DropProfile(mn, 0.0, f"Unlocks around Lv {mn} - {hint}")
    if level > mx + 10:
        w *= 0.3
        hint = "Outlevelled for natural drops - " + hint

    cap = STAGE_VALUE_CAP.get(act_label, 1e9)
    if item.exalt_value > cap:
        w *= (cap / item.exalt_value) ** 0.7  # rarity proxy
    return DropProfile(mn, w, hint + " (estimate)")
