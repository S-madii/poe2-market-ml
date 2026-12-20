"""Market map tiles: one tile per item in a category, sized by 24h
traded volume and coloured by 7d price change. Pure function over the
live market data — no new network calls.
"""
from __future__ import annotations

from dataclasses import dataclass

from poe2_market_ml.data.fetcher import MarketItem


@dataclass
class MapTile:
    item: MarketItem
    size_rank: int  # 0 = largest tile, 3 = smallest
    change_7d: float


def treemap_tiles(items: list[MarketItem], category: str, limit: int = 40) -> list[MapTile]:
    """Top `limit` items of the category by 24h volume, largest first.
    size_rank splits the list into volume quartiles so the UI can give
    the biggest items the biggest tiles."""
    rows = [it for it in items if it.category == category and it.volume_divine > 0]
    rows.sort(key=lambda it: it.volume_divine, reverse=True)
    rows = rows[:limit]
    tiles = []
    for i, it in enumerate(rows):
        rank = min(3, (i * 4) // max(1, len(rows)))
        tiles.append(MapTile(item=it, size_rank=rank, change_7d=it.total_change_7d))
    return tiles


def tile_color(change_7d: float) -> str:
    """Tile fill for a 7d change: muted teal-green up, muted brick red
    down, warm grey when flat."""
    if change_7d >= 2:
        return "#2e7d54"
    if change_7d <= -2:
        return "#b44434"
    return "#8a7f6a"
