"""Handicap calculations (architecture section 5).

Course Handicap follows the World Handicap System formula:
    Course Handicap = Handicap Index x (Slope / 113) + (Course Rating - Par)
Plus handicaps are represented as negative Handicap Index values (e.g. +2.1 -> -2.1).
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from .types import HoleInfo


def _round_half_up(value: Decimal | float) -> int:
    """Round .5 away from zero, so plus handicaps round the same way as positive ones."""
    d = Decimal(str(value))
    magnitude = int(abs(d).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return magnitude if d >= 0 else -magnitude


def course_handicap(handicap_index: float, slope: int, course_rating: float, par: int) -> int:
    raw = Decimal(str(handicap_index)) * Decimal(slope) / Decimal(113) + (
        Decimal(str(course_rating)) - Decimal(par)
    )
    return _round_half_up(raw)


def playing_handicap(course_hcp: int, allowance_pct: float = 100.0) -> int:
    return _round_half_up(Decimal(course_hcp) * Decimal(str(allowance_pct)) / Decimal(100))


def strokes_per_hole(
    handicap: int, holes: list[HoleInfo], max_per_hole: int | None = None
) -> dict[int, int]:
    """Allocate handicap strokes to holes by stroke index.

    Works for 9- and 18-hole layouts. Stroke indexes are ranked within the holes given,
    so a 9-hole layout with indexes 1,3,5...17 is handled correctly. Plus handicaps
    give strokes back starting at the highest stroke index.
    """
    n = len(holes)
    if n == 0:
        return {}
    ranked = sorted(holes, key=lambda h: h.stroke_index)
    rank = {h.number: i + 1 for i, h in enumerate(ranked)}
    result: dict[int, int] = {}
    if handicap >= 0:
        base, extra = divmod(handicap, n)
        for h in holes:
            result[h.number] = base + (1 if rank[h.number] <= extra else 0)
    else:
        base, extra = divmod(-handicap, n)
        for h in holes:
            result[h.number] = -(base + (1 if rank[h.number] > n - extra else 0))
    if max_per_hole is not None:
        result = {k: max(-max_per_hole, min(v, max_per_hole)) for k, v in result.items()}
    return result


def net_scores(
    gross: dict[int, int], handicap: int, holes: list[HoleInfo], max_per_hole: int | None = None
) -> dict[int, int]:
    alloc = strokes_per_hole(handicap, holes, max_per_hole)
    return {hole: score - alloc.get(hole, 0) for hole, score in gross.items()}
