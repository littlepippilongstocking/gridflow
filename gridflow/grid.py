"""Slice a screenshot of an Instagram profile grid into individual tiles.

Expected input: a screenshot cropped to the grid area (3 columns of tiles).
A little margin, or a partial last row, is fine. Tiles are returned in
Instagram order: top-left first (most recent post), reading row by row.
"""
from __future__ import annotations

from typing import List, Optional, Tuple

import numpy as np
from PIL import Image

COLUMNS = 3


def _separator_lines(profile: np.ndarray, length: int, min_gap: int = 1, max_gap_frac: float = 0.06) -> List[Tuple[int, int]]:
    """Find runs of 'flat' lines (gaps between tiles) in a 1-D flatness profile.

    profile: per-line standard deviation (low = uniform line = likely a gap).
    Returns [(start, end)] runs that are thin enough to be gaps, not tiles.
    """
    thresh = max(2.0, float(np.percentile(profile, 15)) * 1.5)
    flat = profile < thresh
    runs: List[Tuple[int, int]] = []
    i = 0
    n = len(flat)
    while i < n:
        if flat[i]:
            j = i
            while j < n and flat[j]:
                j += 1
            if (j - i) >= min_gap and (j - i) <= max(2, int(length * max_gap_frac)):
                runs.append((i, j))
            i = j
        else:
            i += 1
    return runs


def _cuts_from_runs(runs: List[Tuple[int, int]], length: int) -> List[int]:
    """Turn gap runs into cut positions (gap centres), always including 0 and length."""
    cuts = [0]
    for s, e in runs:
        c = (s + e) // 2
        if c - cuts[-1] > 8:  # ignore gaps right at the edge or duplicates
            cuts.append(c)
    if length - cuts[-1] > 8:
        cuts.append(length)
    return cuts


def _regular(cuts: List[int], tol: float = 0.12) -> bool:
    """True if the segments between cuts are roughly equal (ignoring a short last one)."""
    if len(cuts) < 3:
        return False
    segs = np.diff(cuts).astype(float)
    body = segs[:-1] if len(segs) > 2 else segs
    med = np.median(body)
    return bool(np.all(np.abs(body - med) / med < tol))


def slice_grid(img: Image.Image, columns: int = COLUMNS, ratio_hint: Optional[float] = None) -> Tuple[List[Image.Image], float]:
    """Return (tiles, tile_ratio) where tile_ratio = width / height of a tile.

    Strategy: detect thin uniform gap lines between tiles. If that fails,
    fall back to an even split using columns and ratio_hint (default 3:4).
    """
    rgb = np.asarray(img.convert("RGB"), dtype=np.float32)
    h, w, _ = rgb.shape

    # Column cuts: std of each column across its height, averaged over channels
    col_profile = rgb.std(axis=0).mean(axis=1)
    row_profile = rgb.std(axis=1).mean(axis=1)

    col_cuts = _cuts_from_runs(_separator_lines(col_profile, w), w)
    row_cuts = _cuts_from_runs(_separator_lines(row_profile, h), h)

    if not (len(col_cuts) - 1 == columns and _regular(col_cuts)):
        # even split of width
        col_cuts = [int(round(i * w / columns)) for i in range(columns + 1)]
    tile_w = (col_cuts[-1] - col_cuts[0]) / columns

    rows_ok = len(row_cuts) >= 2 and _regular(row_cuts) if len(row_cuts) > 2 else False
    if rows_ok:
        tile_h = float(np.median(np.diff(row_cuts)[:-1] if len(row_cuts) > 2 else np.diff(row_cuts)))
    else:
        ratio = ratio_hint or 0.75
        tile_h = tile_w / ratio
        n_rows = max(1, int(round(h / tile_h)))
        # If the last row is clearly partial, drop it below.
        row_cuts = [int(round(i * tile_h)) for i in range(n_rows + 1)]
        row_cuts[-1] = min(row_cuts[-1], h)

    tiles: List[Image.Image] = []
    for r in range(len(row_cuts) - 1):
        top, bottom = row_cuts[r], row_cuts[r + 1]
        if (bottom - top) < 0.6 * tile_h:  # partial last row: skip
            continue
        for c in range(len(col_cuts) - 1):
            left, right = col_cuts[c], col_cuts[c + 1]
            # trim a few pixels so the gap lines never leak into the tile
            pad = max(1, int(min(right - left, bottom - top) * 0.01))
            tile = img.crop((left + pad, top + pad, right - pad, bottom - pad))
            if _is_blank(tile):
                continue
            tiles.append(tile)
    return tiles, float(tile_w / tile_h)


def _is_blank(tile: Image.Image) -> bool:
    arr = np.asarray(tile.convert("L"), dtype=np.float32)
    return float(arr.std()) < 3.0
