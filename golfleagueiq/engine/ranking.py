"""Competition Results Engine: tie rules and final rankings (architecture section 16)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Generic, TypeVar

T = TypeVar("T")

TIE_SHARE = "share"          # tied golfers share the position (1, 2, 2, 4)
TIE_COUNTBACK = "countback"  # break ties on last 9, 6, 3, 1 holes


@dataclass
class Ranked(Generic[T]):
    position: int
    tied: bool
    item: T


def rank(
    items: Sequence[T],
    key: Callable[[T], float],
    higher_is_better: bool = True,
    tiebreak: Callable[[T], tuple] | None = None,
) -> list[Ranked[T]]:
    """Rank items. ``tiebreak`` returns a tuple compared in the same direction as ``key``."""

    def full_key(item: T) -> tuple:
        k = (key(item),) + (tiebreak(item) if tiebreak else ())
        return tuple(-x for x in k) if higher_is_better else k

    ordered = sorted(items, key=full_key)
    out: list[Ranked[T]] = []
    for i, item in enumerate(ordered):
        if i > 0 and full_key(item) == full_key(ordered[i - 1]):
            position = out[-1].position
        else:
            position = i + 1
        out.append(Ranked(position, False, item))
    counts: dict[int, int] = {}
    for r in out:
        counts[r.position] = counts.get(r.position, 0) + 1
    for r in out:
        r.tied = counts[r.position] > 1
    return out


def countback_tuple(per_hole: dict[int, int], hole_order: list[int]) -> tuple:
    """Sum of the last 9, 6, 3 and final hole (by playing order)."""
    def last(n: int) -> int:
        return sum(per_hole.get(h, 0) for h in hole_order[-n:])

    return (last(9), last(6), last(3), last(1))
