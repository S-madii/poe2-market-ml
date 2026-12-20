"""Market map tiles: the top items of a category by 24h traded volume,
coloured by 7d price change. Pure functions over the live market data —
no new network calls.

Tile area is scaled by log volume, not raw volume (0.7.1). Raw volume
is far too skewed to draw: Chaos Orb and Divine Orb each trade about
200,000 Divine a day while most currency items trade under 100, so
linear sizing gave those two tiles almost the whole map and squeezed
everything else into unreadable slivers. With log1p weights the
biggest tile is a few percent of the map and a 100-Divine item still
gets a visible, readable tile. Items below the top N are grouped into
one "Other" tile, so there is never a strip of slivers with truncated
one-letter names.

The layout is a balanced-row treemap: the tiles fill the whole area
with no overlaps and no gaps, each tile's area proportional to its weight.
The 7d % shown on a tile is the poe.ninja value, except Exalted Orb,
which is the unit the Ex prices are in and so shows 0.0%.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from poe2_market_ml.data.fetcher import MarketItem
from poe2_market_ml.domain.indicators import display_change_7d

# How many items get their own tile. The rest are grouped into one
# "Other" tile instead of being drawn as slivers.
MAP_TILE_LIMIT = 24


@dataclass
class MapTile:
    item: MarketItem | None
    # None means poe.ninja did not give enough sparkline history for a
    # 7d change. The tile is dark grey rather than coloured by a guess.
    change_7d: float | None
    # Layout weight: tile area is proportional to this. Log-scaled
    # volume (see module docstring), never raw volume.
    weight: float = 0.0
    # Rect in layout coordinates: (x, y, width, height).
    rect: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    # Grouped "Other" tile only: how many items it collects and their
    # combined 24h volume in Divine.
    grouped_count: int = 0
    grouped_volume: float = 0.0

    @property
    def is_group(self) -> bool:
        return self.grouped_count > 0

    @property
    def name(self) -> str:
        if self.item is not None:
            return self.item.name
        return f"Other ({self.grouped_count} items)"


def treemap_tiles(items: list[MarketItem], category: str,
                  limit: int = MAP_TILE_LIMIT) -> list[MapTile]:
    """Top `limit` items of the category by 24h volume, largest first,
    with the rest grouped into one "Other" tile at the end."""
    rows = [it for it in items if it.category == category and it.volume_divine > 0]
    rows.sort(key=lambda it: it.volume_divine, reverse=True)
    tiles = []
    for it in rows[:limit]:
        # Exalted Orb is the price unit and always shows 0.0%. Other
        # items need a full 7-point sparkline before a 7d % is shown.
        change = (display_change_7d(it.name, it.total_change_7d)
                  if it.name == "Exalted Orb" or len(it.sparkline) >= 7 else None)
        tiles.append(MapTile(item=it, change_7d=change,
                             weight=math.log1p(it.volume_divine)))
    rest = rows[limit:]
    if rest:
        grouped_volume = sum(it.volume_divine for it in rest)
        # The group tile's weight is the log of the combined volume,
        # not the sum of logs — the sum would make it the biggest
        # tile on the map.
        tiles.append(MapTile(item=None, change_7d=None,
                             weight=math.log1p(grouped_volume),
                             grouped_count=len(rest),
                             grouped_volume=grouped_volume))
    return tiles


def tile_color(change_7d: float | None, *, grouped: bool = False) -> str:
    """Tile fill on a capped colour scale: deep red at -15%, muted
    grey-brown at 0%, bright green at +15%. Items with no change data
    are dark grey; the grouped smaller-items tile is a separate dark
    warm grey and is hatched by the widget."""
    if grouped:
        return "#4a443c"
    if change_7d is None:
        return "#3a3835"
    capped = max(-15.0, min(15.0, float(change_7d)))
    if capped < 0:
        start, end, t = (0x6F, 0x66, 0x5B), (0x8F, 0x2D, 0x2D), -capped / 15.0
    else:
        start, end, t = (0x6F, 0x66, 0x5B), (0x1F, 0x9D, 0x55), capped / 15.0
    rgb = tuple(round(a + (b - a) * t) for a, b in zip(start, end))
    return "#%02x%02x%02x" % rgb


def layout_treemap(tiles: list[MapTile], width: float, height: float) -> list[MapTile]:
    """Balanced-row treemap: assign each tile a rect so the rects tile
    the whole width x height area with no overlap and no gap, each
    tile's area proportional to its weight (log volume).

    Tiles are sorted largest-first and split into contiguous rows of
    near-equal total weight. A classic squarified layout left the last
    tile as a full-width strip a few pixels tall; balanced rows keep
    every tile close to square and readable at both window sizes.
    Returns the same tiles with `rect` set."""
    if not tiles or width <= 0 or height <= 0:
        return tiles

    def weight_of(tile: MapTile) -> float:
        if tile.weight > 0:
            return tile.weight
        # Tiles built by hand without a weight fall back to log volume.
        return math.log1p(max(0.0, tile.item.volume_divine)) if tile.item else 0.0

    ordered = sorted(tiles, key=weight_of, reverse=True)
    weights = [weight_of(t) for t in ordered]
    total = sum(weights)
    if total <= 0:
        return tiles

    n = len(ordered)
    # Row count from tile count, not aspect: at the 1000x600 minimum
    # the map is wide and short, and an aspect-based count collapsed
    # 25 tiles into 2 rows of narrow tiles with truncated names.
    # Three rows of ~8 tiles stay readable at both window sizes
    # (icon + 3 lines at 1280x760, 3 text lines at 1000x600).
    rows = max(1, min(n, round(0.6 * math.sqrt(n))))
    # Partition the sorted tiles into `rows` contiguous groups whose
    # total weights are as equal as possible (small DP; n <= 25).
    target = total / rows
    prefix = [0.0]
    for w in weights:
        prefix.append(prefix[-1] + w)
    inf = float("inf")
    # dp[r][i] = best cost covering the first i tiles with r rows.
    dp = [[inf] * (n + 1) for _ in range(rows + 1)]
    cut = [[0] * (n + 1) for _ in range(rows + 1)]
    dp[0][0] = 0.0
    for r in range(1, rows + 1):
        for i in range(r, n + 1):
            for j in range(r - 1, i):
                if dp[r - 1][j] == inf:
                    continue
                row_weight = prefix[i] - prefix[j]
                cost = dp[r - 1][j] + (row_weight - target) ** 2
                if cost < dp[r][i]:
                    dp[r][i] = cost
                    cut[r][i] = j
    groups: list[tuple[int, int]] = []
    i = n
    for r in range(rows, 0, -1):
        j = cut[r][i]
        groups.append((j, i))
        i = j
    groups.reverse()

    y = 0.0
    for start, end in groups:
        row_weight = prefix[end] - prefix[start]
        row_h = height * row_weight / total
        x = 0.0
        for k in range(start, end):
            tile_w = width * weights[k] / row_weight if row_weight > 0 else 0.0
            ordered[k].rect = (x, y, tile_w, row_h)
            x += tile_w
        y += row_h
    return tiles
