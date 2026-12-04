"""Cubic Bezier motion paths with optional constant-speed traversal."""
from __future__ import annotations

import math
from functools import lru_cache
from typing import Sequence, Tuple

Pt = Tuple[float, float]


def ease(u: float, mode: str) -> float:
    u = max(0.0, min(1.0, u))
    if mode == "ease_in":
        return u * u
    if mode == "ease_out":
        return 1 - (1 - u) * (1 - u)
    if mode == "ease_in_out":
        return u * u * (3 - 2 * u)
    return u


def point(p0: Pt, p1: Pt, p2: Pt, p3: Pt, s: float) -> Pt:
    m = 1 - s
    a, b, c, d = m * m * m, 3 * m * m * s, 3 * m * s * s, s * s * s
    return (a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0],
            a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1])


@lru_cache(maxsize=256)
def _arc_table(p0: Pt, p1: Pt, p2: Pt, p3: Pt, aspect: float, n: int = 200):
    """Cumulative arc length at n+1 evenly spaced parameter values.

    `aspect` (width/height) makes distances isotropic in screen space, because
    the control points are stored normalised to the frame.
    """
    lengths = [0.0]
    prev = point(p0, p1, p2, p3, 0.0)
    total = 0.0
    for i in range(1, n + 1):
        cur = point(p0, p1, p2, p3, i / n)
        total += math.hypot((cur[0] - prev[0]) * aspect, cur[1] - prev[1])
        lengths.append(total)
        prev = cur
    return tuple(lengths)


def param_for_distance(p0: Pt, p1: Pt, p2: Pt, p3: Pt, frac: float, aspect: float = 1.0) -> float:
    table = _arc_table(p0, p1, p2, p3, aspect)
    total = table[-1]
    if total <= 1e-9:
        return frac
    target = frac * total
    lo, hi = 0, len(table) - 1
    while lo < hi:
        mid = (lo + hi) // 2
        if table[mid] < target:
            lo = mid + 1
        else:
            hi = mid
    i = max(1, lo)
    seg = table[i] - table[i - 1]
    f = 0.0 if seg <= 1e-12 else (target - table[i - 1]) / seg
    n = len(table) - 1
    return ((i - 1) + f) / n


def position_on_path(pts: Sequence[Sequence[float]], u: float, easing: str = "linear",
                     constant_speed: bool = True, aspect: float = 1.0) -> Pt:
    """Position along the path at normalised time u (0..1)."""
    p0, p1, p2, p3 = (tuple(map(float, p)) for p in pts)
    e = ease(u, easing)
    s = param_for_distance(p0, p1, p2, p3, e, aspect) if constant_speed else e
    return point(p0, p1, p2, p3, s)


def sample(pts: Sequence[Sequence[float]], n: int = 64):
    p0, p1, p2, p3 = (tuple(map(float, p)) for p in pts)
    return [point(p0, p1, p2, p3, i / n) for i in range(n + 1)]
