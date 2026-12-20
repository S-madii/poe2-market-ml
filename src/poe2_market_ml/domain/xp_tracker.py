"""Manual XP tracker.

There is no honest way for a desktop app to read XP from the game
without reading game memory or OCR-ing the screen, and this app does
neither. So the tracker is manual: the user types their current level
and XP % (as shown in-game), and the tracker records it with a time.
From two or more entries it reports how much XP was gained and how
fast, in levels per hour. With fewer than two entries it reports
nothing — one reading cannot show a gain.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class XpEntry:
    level: int
    xp_pct: float  # 0 <= xp_pct < 100, as shown in-game
    at: float  # epoch seconds


def validate_entry(level: int, xp_pct: float) -> str | None:
    """Return an error message, or None if the entry is usable."""
    if level < 1:
        return "Level must be at least 1."
    if not 0.0 <= xp_pct < 100.0:
        return "XP % must be between 0 and 100."
    return None


@dataclass
class XpSummary:
    levels_gained: float
    hours: float
    levels_per_hour: float | None
    entries: int


def xp_summary(entries: list[XpEntry]) -> XpSummary | None:
    """Summarise gains between the first and last entries, or None.

    Returns None when there are fewer than two entries, when the last
    entry is not after the first, or when XP went backwards (the user
    typed a wrong level, or died and lost XP — either way the numbers
    cannot be trusted, so no rate is reported).
    """
    if len(entries) < 2:
        return None
    ordered = sorted(entries, key=lambda e: e.at)
    first, last = ordered[0], ordered[-1]
    hours = (last.at - first.at) / 3600.0
    if hours <= 0:
        return None
    gained = (last.level - first.level) + (last.xp_pct - first.xp_pct) / 100.0
    if gained < 0:
        return None
    return XpSummary(
        levels_gained=round(gained, 3),
        hours=round(hours, 2),
        levels_per_hour=round(gained / hours, 3) if hours > 0 else None,
        entries=len(entries),
    )
