"""Market map tiles: one tile per item in a category, sized by 24h
traded volume and coloured by 7d price change. Pure functions over the
live market data — no new network calls.

The layout is a squarified treemap: the tiles fill the whole area with
no overlaps and no gaps, each tile's area proportional to the item's
24h volume. The 7d % shown on a tile is the poe.ninja value, except
Exalted Orb, which is the unit the Ex prices are in and so shows 0.0%.
"""
from __future__ import annotations

from dataclasses import dataclass

from poe2_market_ml.data.fetcher import MarketItem
from poe2_market_ml.domain.indicators import display_change_7d


@dataclass
class MapTile:
    item: MarketItem
    change_7d: float
    # Rect in layout coordinates: (x, y, width, height).
    rect: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)


def treemap_tiles(items: list[MarketItem], category: str, limit: int = 40) -> list[MapTile]:
    """Top `limit` items of the category by 24h volume, largest first."""
    rows = [it for it in items if it.category == category and it.volume_divine > 0]
    rows.sort(key=lambda it: it.volume_divine, reverse=True)
    rows = rows[:limit]
    return [MapTile(item=it, change_7d=display_change_7d(it.name, it.total_change_7d)) for it in rows]


def tile_color(change_7d: float) -> str:
    """Tile fill for a 7d change: muted teal-green up, muted brick red
    down, warm grey when flat."""
    if change_7d >= 2:
        return "#2e7d54"
    if change_7d <= -2:
        return "#b44434"
    return "#8a7f6a"


def layout_treemap(tiles: list[MapTile], width: float, height: float) -> list[MapTile]:
    """Squarified treemap: assign each tile a rect so the rects tile the
    whole width x height area with no overlap and no gap, each tile's
    area proportional to its item's 24h volume. Returns the same tiles
    with `rect` set. An empty list or a zero area returns no rects."""
    if not tiles or width <= 0 or height <= 0:
        return tiles
    total_vol = sum(max(0.0, t.item.volume_divine) for t in tiles)
    if total_vol <= 0:
        return tiles
    scale = (width * height) / total_vol
    areas = [max(0.0, t.item.volume_divine) * scale for t in tiles]

    def worst(row_areas: list[float], side: float) -> float:
        if not row_areas:
            return float("inf")
        total = sum(row_areas)
        if total <= 0:
            return float("inf")
        worst_ratio = 0.0
        for a in row_areas:
            if a <= 0:
                continue
            ratio = max((side * side * a) / (total * total), (total * total) / (side * side * a))
            worst_ratio = max(worst_ratio, ratio)
        return worst_ratio

    def layout_row(row: list[tuple[MapTile, float]], x: float, y: float,
                   w: float, h: float, horizontal: bool) -> tuple[float, float, float, float]:
        total = sum(a for _, a in row)
        if total <= 0:
            return x, y, w, h
        if horizontal:
            row_h = total / w
            cx = x
            for tile, a in row:
                tile_w = a / row_h
                tile.rect = (cx, y, tile_w, row_h)
                cx += tile_w
            return x, y + row_h, w, h - row_h
        row_w = total / h
        cy = y
        for tile, a in row:
            tile_h = a / row_w
            tile.rect = (x, cy, row_w, tile_h)
            cy += tile_h
        return x + row_w, y, w - row_w, h

    remaining = list(zip(tiles, areas))
    x, y, w, h = 0.0, 0.0, float(width), float(height)
    while remaining:
        horizontal = w >= h
        side = w if horizontal else h
        row: list[tuple[MapTile, float]] = [remaining.pop(0)]
        while remaining:
            if worst([a for _, a in row] + [remaining[0][1]], side) <= worst([a for _, a in row], side):
                row.append(remaining.pop(0))
            else:
                break
        x, y, w, h = layout_row(row, x, y, w, h, horizontal)
    return tiles
