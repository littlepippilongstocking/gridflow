"""Smooth visual flow ordering.

Everything is a shortest-path problem over image "distances": we want each
photo to look similar to its neighbours so that the eye drifts gradually from
one theme to the next (sea -> sea -> coastline -> forest -> autumn).
"""
from __future__ import annotations

import itertools
from typing import Callable, Dict, List, Optional, Sequence

import numpy as np

from .imaging import Profile, distance

BRUTE_FORCE_LIMIT = 8  # up to 8 items we try every permutation (40320)


def distance_matrix(profiles: Sequence[Profile]) -> np.ndarray:
    n = len(profiles)
    m = np.zeros((n, n))
    for i in range(n):
        for j in range(i + 1, n):
            m[i, j] = m[j, i] = distance(profiles[i], profiles[j])
    return m


def _path_cost(order: Sequence[int], m: np.ndarray, start_cost: Optional[np.ndarray]) -> float:
    cost = 0.0
    if start_cost is not None and len(order):
        cost += start_cost[order[0]]
    for a, b in zip(order, order[1:]):
        cost += m[a, b]
    return cost


def _two_opt(order: List[int], cost: Callable[[Sequence[int]], float]) -> List[int]:
    best = list(order)
    best_cost = cost(best)
    improved = True
    while improved:
        improved = False
        n = len(best)
        for i in range(0, n - 1):
            for j in range(i + 1, n):
                cand = best[:i] + best[i:j + 1][::-1] + best[j + 1:]
                c = cost(cand)
                if c + 1e-12 < best_cost:
                    best, best_cost, improved = cand, c, True
    return best


def best_path(m: np.ndarray, start_cost: Optional[np.ndarray] = None) -> List[int]:
    """Order of indices minimising sum of adjacent distances.

    start_cost[i]: extra cost for putting item i first (distance to the
    current grid's latest tile). None means any start is fine.
    """
    n = m.shape[0]
    if n <= 1:
        return list(range(n))
    cost = lambda o: _path_cost(o, m, start_cost)  # noqa: E731
    if n <= BRUTE_FORCE_LIMIT:
        return list(min(itertools.permutations(range(n)), key=cost))
    # nearest neighbour from the best start, then 2-opt
    starts = range(n) if start_cost is None else [int(np.argmin(start_cost))]
    best: List[int] = []
    best_c = float("inf")
    for s in starts:
        order = [s]
        left = set(range(n)) - {s}
        while left:
            nxt = min(left, key=lambda j: m[order[-1], j])
            order.append(nxt)
            left.remove(nxt)
        order = _two_opt(order, cost)
        c = cost(order)
        if c < best_c:
            best, best_c = order, c
    return best


def order_photos(profiles: Sequence[Profile], anchor: Optional[Profile] = None) -> List[int]:
    """Order photos inside one post (carousel).

    The first photo becomes the post's cover, so it should sit comfortably
    next to the grid's most recent tile (anchor). The rest follow smoothly.
    """
    if not profiles:
        return []
    m = distance_matrix(profiles)
    start = np.array([distance(anchor, p) for p in profiles]) if anchor else None
    return best_path(m, start)


def _grid_cost(order: Sequence[int], covers: Sequence[Profile], grid: Sequence[Profile], columns: int = 3,
               pinned: int = 0) -> float:
    """Cost of a queue order given the existing grid.

    Pinned posts stay at the very top of the grid, so new posts are inserted right
    after them. The post published LAST ends up at the first unpinned slot, so the
    final grid reads:
        grid[0 .. pinned-1]  (pinned, fixed) , order[-1], ..., order[0] , grid[pinned ..]
    We score the edges (horizontal i/i+1 and vertical i/i+columns, the latter at 0.7)
    that touch a newly placed cover, each once.
    """
    new = [covers[i] for i in reversed(order)]
    seq: List[Profile] = list(grid[:pinned]) + new + list(grid[pinned:])
    start, end = pinned, pinned + len(new)
    cost = 0.0
    for i in range(start, end):
        # right neighbour (next column, same row)
        if (i + 1) % columns != 0 and i + 1 < len(seq):
            cost += distance(seq[i], seq[i + 1])
        # left neighbour only when it is outside the new block (avoid double counting)
        if i % columns != 0 and i - 1 >= 0 and i - 1 < start:
            cost += distance(seq[i - 1], seq[i])
        # down neighbour
        if i + columns < len(seq):
            cost += 0.7 * distance(seq[i], seq[i + columns])
        # up neighbour only when it is a pinned tile above the new block
        if i - columns >= 0 and i - columns < start:
            cost += 0.7 * distance(seq[i - columns], seq[i])
    return cost


def order_posts(covers: Sequence[Profile], grid: Sequence[Profile], columns: int = 3, pinned: int = 0) -> List[int]:
    """Order unpublished posts so the finished grid flows well.

    `pinned` is how many leading grid tiles are pinned and stay on top; new posts
    are placed just below them. Returns indices into `covers`, in publish order.
    """
    n = len(covers)
    if n <= 1:
        return list(range(n))
    pinned = max(0, min(pinned, len(grid)))
    cost = lambda o: _grid_cost(o, covers, grid, columns, pinned)  # noqa: E731
    if n <= BRUTE_FORCE_LIMIT:
        return list(min(itertools.permutations(range(n)), key=cost))
    # greedy: next post = closest to the last placed cover, then 2-opt on the grid cost
    anchor = grid[pinned] if len(grid) > pinned else (grid[0] if grid else None)
    order: List[int] = []
    left = set(range(n))
    while left:
        if order:
            ref = covers[order[-1]]
        elif anchor:
            ref = anchor
        else:
            ref = None
        nxt = min(left, key=lambda j: distance(ref, covers[j]) if ref else 0)
        order.append(nxt)
        left.remove(nxt)
    return _two_opt(order, cost)


def flow_report(profiles: Sequence[Profile], order: Sequence[int]) -> Dict[str, object]:
    """Describe how smooth an ordering is: per-step distances and the worst jump."""
    steps = [float(distance(profiles[a], profiles[b])) for a, b in zip(order, order[1:])]
    return {
        "steps": steps,
        "total": float(sum(steps)),
        "max_jump": float(max(steps)) if steps else 0.0,
        "mean_jump": float(np.mean(steps)) if steps else 0.0,
    }
