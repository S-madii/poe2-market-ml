"""
Act / level -> realistic drop availability (ESTIMATES, hand-tuned, not datamined).

Two signals are combined:
  1. Rules per category (which tier of an item can drop in which level range).
  2. A price-rarity proxy: very expensive items are rare by definition, so their
     weight decays when they cost far more than what a character at that stage
     realistically finds.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from poe2_market_ml.data.fetcher import MarketItem

_RULES_PATH = Path(__file__).with_name("drop_rules.json")


def validate_drop_rules(rules: dict) -> None:
    """Validate the hand-tuned drop rules; raise ValueError with a clear reason.

    These rules are estimates, not datamined data — but a corrupt or
    half-edited file must fail with a readable message, not crash the app
    at import time with a bare KeyError/JSON error.
    """
    if not isinstance(rules, dict):
        raise ValueError("drop_rules.json: top level must be an object")
    for key in ("acts", "stage_value_cap", "campaign_currency", "endgame_essences"):
        if key not in rules:
            raise ValueError(f"drop_rules.json: missing required section {key!r}")
    for act, span in rules["acts"].items():
        if not (isinstance(span, list) and len(span) == 2 and all(isinstance(x, int) for x in span)):
            raise ValueError(f"drop_rules.json: act {act!r} must be [min_level, max_level]")
        if not (1 <= span[0] <= span[1] <= 100):
            raise ValueError(f"drop_rules.json: act {act!r} has an impossible level range {span}")
    for act, cap in rules["stage_value_cap"].items():
        if not isinstance(cap, (int, float)) or cap <= 0:
            raise ValueError(f"drop_rules.json: stage_value_cap for {act!r} must be a positive number")
    if not isinstance(rules["endgame_essences"], list):
        raise ValueError("drop_rules.json: endgame_essences must be a list")


try:
    _RULES = json.loads(_RULES_PATH.read_text(encoding="utf-8"))
    validate_drop_rules(_RULES)
except (json.JSONDecodeError, ValueError, OSError) as exc:
    raise RuntimeError(f"Cannot load drop rules from {_RULES_PATH}: {exc}") from exc

ACTS: dict[str, tuple[int, int]] = {k: (int(v[0]), int(v[1])) for k, v in _RULES["acts"].items()}
STAGE_VALUE_CAP: dict[str, float] = {k: float(v) for k, v in _RULES["stage_value_cap"].items()}
CAMPAIGN_CURRENCY: dict[str, tuple[int, float, str]] = {
    k: (int(v[0]), float(v[1]), str(v[2])) for k, v in _RULES["campaign_currency"].items()
}
ENDGAME_ESSENCES: tuple[str, ...] = tuple(_RULES["endgame_essences"])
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

    # No rule knows this category's drop source — say so, instead of
    # inventing an act. The weight is a guess (endgame-only) and the hint
    # says unknown, so the Advisor can show "Unknown" honestly.
    return 65, 100, 0.6, f"Unknown drop source — {cat} (estimate)"


def where_to_get(item: MarketItem, act_label: str, player_level: int) -> str:
    """Where an item drops, for the player's current act — act first, then source.

    e.g. "Act 2 (Lv 17–32) · Drop (Act 2+) (estimate)". Unknown sources
    stay unknown: "Act 4 (Lv 46–54) · Unknown drop source — Fragments (estimate)".
    """
    prof = evaluate_for_stage(item, act_label, player_level)
    hint = prof.source_hint
    if not hint.endswith("(estimate)"):
        hint += " (estimate)"
    return f"{act_label} · {hint}"


def farm_explanation(item: MarketItem, act_label: str, player_level: int,
                     liquidity: float, score: float) -> str:
    """One line explaining a farm ranking, in the Advisor's own terms:
    value × liquidity × how realistic the drop is at this stage.
    """
    prof = evaluate_for_stage(item, act_label, player_level)
    return (f"{item.exalt_value:.1f} Ex · liquidity {liquidity:.0f}/100 · "
            f"drop realism {prof.farm_weight:.2f} · {prof.source_hint} · score {score:.1f}")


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
