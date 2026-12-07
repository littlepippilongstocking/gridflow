"""Slice a screenshot of an Instagram profile grid into individual tiles.

Works on a full phone screenshot (status bar, profile header, tab bar and all)
or on a screenshot already cropped to the grid. Tiles are returned in
Instagram order: top-left first (most recent post), reading row by row.

How: the app background (black or white) is found from the image border.
Tile columns are separated by thin background-only gap columns; tile rows are
runs of rows that are not background-only. Short non-background runs (status
bar text, icons) are rejected because they are far shorter than a tile.
"""
from __future__ import annotations

from typing import List, Optional, Tuple

import numpy as np
from PIL import Image

COLUMNS = 3
BG_TOLERANCE = 18        # per-channel distance to count a pixel as background
MAX_WORK_WIDTH = 1200    # analysis is done on a downscaled copy for speed


def _background_colour(rgb: np.ndarray) -> np.ndarray:
    """Most common colour along the image border, quantised to 8 levels."""
    h, w, _ = rgb.shape
    border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]], axis=0)
    q = (border // 32).astype(np.int64)
    keys = q[:, 0] * 64 + q[:, 1] * 8 + q[:, 2]
    best = np.bincount(keys).argmax()
    sel = border[keys == best]
    return sel.mean(axis=0)


def _runs(mask: np.ndarray) -> List[Tuple[int, int]]:
    """[(start, end)] of consecutive True entries, end exclusive."""
    out: List[Tuple[int, int]] = []
    n = len(mask)
    i = 0
    while i < n:
        if mask[i]:
            j = i
            while j < n and mask[j]:
                j += 1
            out.append((i, j))
            i = j
        else:
            i += 1
    return out


def detect_layout(rgb: np.ndarray, columns: int = COLUMNS) -> Optional[Tuple[List[Tuple[int, int]], List[Tuple[int, int]]]]:
    """Return (column spans, row spans) of tiles in pixel coords, or None if not found."""
    h, w, _ = rgb.shape
    bg = _background_colour(rgb)
    is_bg = (np.abs(rgb - bg) <= BG_TOLERANCE).all(axis=2)   # (h, w) bool

    # --- columns: fraction of background pixels in each column over the full height
    col_bg = is_bg.mean(axis=0)
    sep_cols = _runs(col_bg > 0.90)
    # gaps are thin; image margins may be thick (keep them too, they bound the grid)
    tile_cols = _runs(~(col_bg > 0.90))
    tile_cols = [(s, e) for s, e in tile_cols if (e - s) > w * 0.15]
    if len(tile_cols) != columns:
        return None
    widths = [e - s for s, e in tile_cols]
    if max(widths) - min(widths) > 0.08 * max(widths):
        return None
    tile_w = float(np.median(widths))
    x0, x1 = tile_cols[0][0], tile_cols[-1][1]

    # --- rows: within the grid's x-range, background fraction per row
    row_bg = is_bg[:, x0:x1].mean(axis=1)
    content_rows = _runs(row_bg < 0.97)
    # a tile row is tall: at least half a tile width; icons and text are much shorter
    tile_rows = [(s, e) for s, e in content_rows if (e - s) >= 0.5 * tile_w]
    if not tile_rows:
        return None
    heights = [e - s for s, e in tile_rows]
    tile_h = float(np.median(heights[:-1])) if len(heights) > 1 else float(heights[0])
    # the last row may be cut off by the tab bar: keep it only if it is nearly full height
    tile_rows = [(s, e) for s, e in tile_rows if (e - s) >= 0.85 * tile_h]
    # rows must be plausibly tile shaped (between 1:1 and 3:4, with slack)
    ratio = tile_w / tile_h
    if not (0.6 <= ratio <= 1.4):
        return None
    _ = sep_cols
    return tile_cols, tile_rows


def _is_blank(tile: Image.Image) -> bool:
    """An empty grid slot: nearly every pixel is one flat colour (a scrollbar line may cross it)."""
    small = tile.copy()
    small.thumbnail((64, 64))
    arr = np.asarray(small.convert("RGB"), dtype=np.float32).reshape(-1, 3)
    centre = np.median(arr, axis=0)
    near = (np.abs(arr - centre) <= BG_TOLERANCE).all(axis=1).mean()
    return bool(near > 0.95)


def _snap_boundaries(gray: np.ndarray, bounds: List[int], axis: int,
                     cell_ranges: List[Tuple[int, int]], window: int) -> List[int]:
    """Nudge interior cut positions onto the real separator line between tiles.

    Instagram tiles are divided by thin, uniform separators that are a fixed
    number of pixels wide, so they are not spaced evenly when the image is cut
    into equal fractions. For each interior boundary we search a small window
    for the line that is most uniform *within each tile cell* (lowest average
    per-cell standard deviation): that is the separator. Only interior cuts are
    moved; the outer crop edges stay put.
    """
    length = gray.shape[axis]
    refined = list(bounds)
    for i in range(1, len(bounds) - 1):
        est = bounds[i]
        lo, hi = max(1, est - window), min(length - 2, est + window)
        if hi <= lo:
            continue
        best_pos, best_score = est, None
        for pos in range(lo, hi + 1):
            line = gray[pos] if axis == 0 else gray[:, pos]
            score = float(np.mean([line[a:b].std() for a, b in cell_ranges]))
            if best_score is None or score < best_score:
                best_score, best_pos = score, pos
        refined[i] = best_pos
    return refined


def _even_split(img: Image.Image, columns: int, ratio_hint: Optional[float]) -> Tuple[List[Image.Image], float]:
    """Fallback for a screenshot already cropped to the grid with no detectable gaps.

    The columns are estimated as width/columns and the rows from the hint ratio;
    both sets of interior cuts are then snapped onto the real separator lines, so
    a fixed-pixel gap between tiles (which makes the tiles sit slightly unevenly)
    no longer offsets a row or column. If the height does not sit close to a
    whole number of rows (a partial last row or stray margins), fixed-height rows
    are used instead and a short trailing row is dropped.
    """
    w, h = img.size
    ratio = ratio_hint or 0.75
    tile_w = w / columns
    approx_h = tile_w / ratio
    rows_float = h / approx_h
    n_rows = max(1, round(rows_float))

    if abs(rows_float - n_rows) <= 0.15:
        row_bounds = [int(round(r * h / n_rows)) for r in range(n_rows + 1)]
        tile_h = h / n_rows
    else:
        n_rows = max(1, int(rows_float + 0.15))
        row_bounds = [int(round(r * approx_h)) for r in range(n_rows + 1)]
        row_bounds[-1] = min(row_bounds[-1], h)
        tile_h = approx_h

    col_bounds = [int(round(c * tile_w)) for c in range(columns + 1)]

    gray = np.asarray(img.convert("L"), dtype=np.float32)
    col_cells = [(row_bounds[r], row_bounds[r + 1]) for r in range(len(row_bounds) - 1)]
    row_cells = [(col_bounds[c], col_bounds[c + 1]) for c in range(columns)]
    col_bounds = _snap_boundaries(gray, col_bounds, 1, col_cells, max(4, int(tile_w * 0.03)))
    row_bounds = _snap_boundaries(gray, row_bounds, 0, row_cells, max(4, int(tile_h * 0.03)))

    heights = [row_bounds[r + 1] - row_bounds[r] for r in range(len(row_bounds) - 1)]
    tile_h = float(np.median(heights)) if heights else tile_h

    tiles: List[Image.Image] = []
    for r in range(len(row_bounds) - 1):
        top, bottom = row_bounds[r], row_bounds[r + 1]
        if bottom - top < 0.85 * tile_h:
            break
        for c in range(columns):
            tile = img.crop((col_bounds[c], top, col_bounds[c + 1], bottom))
            if not _is_blank(tile):
                tiles.append(tile)
    return tiles, float(tile_w / tile_h)


def slice_grid(img: Image.Image, columns: int = COLUMNS, ratio_hint: Optional[float] = None) -> Tuple[List[Image.Image], float]:
    """Return (tiles, tile_ratio) where tile_ratio = width / height of a tile."""
    img = img.convert("RGB")
    w, h = img.size
    scale = 1.0
    work = img
    if w > MAX_WORK_WIDTH:
        scale = MAX_WORK_WIDTH / w
        work = img.resize((MAX_WORK_WIDTH, int(round(h * scale))), Image.BILINEAR)
    rgb = np.asarray(work, dtype=np.float32)

    layout = detect_layout(rgb, columns)
    if layout is None:
        return _even_split(img, columns, ratio_hint)

    tile_cols, tile_rows = layout
    tiles: List[Image.Image] = []
    tile_w = float(np.median([e - s for s, e in tile_cols]))
    tile_h = float(np.median([e - s for s, e in tile_rows]))
    for (top, bottom) in tile_rows:
        for (left, right) in tile_cols:
            # trim a hair so gap lines never leak in, then map back to full resolution
            pad = max(1, int(min(right - left, bottom - top) * 0.01))
            box = tuple(int(round(v / scale)) for v in (left + pad, top + pad, right - pad, bottom - pad))
            tile = img.crop(box)
            if not _is_blank(tile):
                tiles.append(tile)
    return tiles, float(tile_w / tile_h)


# --------------------------------------------------------------- pinned posts
#
# Instagram overlays a small white pushpin in the top-right corner of a pinned
# tile, and pinned posts are always the leading tiles (up to three). The pin is
# a sparse diagonal silhouette, unlike the solid square "carousel"/"reel" type
# icons, so we match its shape with a normalised cross-correlation against a
# bundled silhouette template. Matching the shape (not raw brightness) means a
# pin is still found when it sits over a bright sky or a white wall, where a
# plain white-blob test would merge the glyph into the background.

from functools import lru_cache
from pathlib import Path as _Path

PIN_GLYPH = _Path(__file__).resolve().parent / "assets" / "pin_glyph.png"
PIN_NCC_THRESHOLD = 0.65   # pins score ~0.83+, other icons ~0.49; wide margin
MAX_PINS = 3


@lru_cache(maxsize=1)
def _pin_template() -> Optional[np.ndarray]:
    if not PIN_GLYPH.exists():
        return None
    return np.asarray(Image.open(PIN_GLYPH).convert("L"), dtype=np.float32) / 255.0


def _best_ncc(field: np.ndarray, tpl: np.ndarray, step: int = 2) -> float:
    """Max normalised cross-correlation of tpl slid over field (same scale)."""
    th, tw = tpl.shape
    H, W = field.shape
    if H < th or W < tw:
        return -1.0
    tc = tpl - tpl.mean()
    tn = float(np.sqrt((tc * tc).sum()))
    if tn < 1e-6:
        return -1.0
    best = -1.0
    for y in range(0, H - th + 1, step):
        for x in range(0, W - tw + 1, step):
            win = field[y:y + th, x:x + tw]
            wc = win - win.mean()
            wn = float(np.sqrt((wc * wc).sum()))
            if wn < 1e-6:
                continue
            v = float((wc * tc).sum()) / (wn * tn)
            if v > best:
                best = v
    return best


def _tile_has_pin(tile: Image.Image) -> bool:
    tpl0 = _pin_template()
    if tpl0 is None:
        return False
    w, h = tile.size
    if w < 40 or h < 40:
        return False
    # top-right corner, where the overlay icons sit
    roi = tile.crop((int(w * 0.68), 0, w, int(h * 0.34))).convert("RGB")
    a = np.asarray(roi, dtype=np.int32)
    mn = a.min(axis=2)
    spread = a.max(axis=2) - mn
    white = ((mn >= 225) & (spread <= 28)).astype(np.float32)   # near-white, neutral
    if white.sum() < 20:                       # no bright glyph at all
        return False
    # the pin is ~0.13 of the tile width; scan a few sizes around that so the
    # match survives different screenshot resolutions
    base = tpl0.shape[0]
    best = -1.0
    for frac in (0.11, 0.13, 0.15, 0.17):
        size = max(16, int(round(w * frac)))
        scale = size / base
        tpl = np.asarray(
            Image.fromarray((tpl0 * 255).astype("uint8")).resize(
                (max(8, int(tpl0.shape[1] * scale)), size), Image.BILINEAR
            ),
            dtype=np.float32,
        ) / 255.0
        best = max(best, _best_ncc(white, tpl))
    return best >= PIN_NCC_THRESHOLD


def detect_pinned_count(tiles: List[Image.Image], max_pins: int = MAX_PINS) -> int:
    """Best-guess number of leading pinned tiles (0..max_pins).

    Pins are contiguous from the top-left, so we count the leading run of tiles
    whose top-right corner carries the pushpin glyph. The result is only a
    guess: the UI lets the user correct it with a click.
    """
    count = 0
    for tile in tiles[:max_pins]:
        if _tile_has_pin(tile):
            count += 1
        else:
            break
    return count
