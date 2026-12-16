"""Player divisions and flights (architecture section 6)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class DivisionRange:
    name: str
    minimum: float | None = None  # inclusive; None = unbounded (plus handicaps are negative)
    maximum: float | None = None  # inclusive; None = unbounded

    def contains(self, value: float) -> bool:
        return (self.minimum is None or value >= self.minimum) and (
            self.maximum is None or value <= self.maximum
        )


HANDICAP_EXAMPLE = [
    DivisionRange("Championship", None, 5.9),
    DivisionRange("A Division", 6.0, 11.9),
    DivisionRange("B Division", 12.0, 17.9),
    DivisionRange("C Division", 18.0, 23.9),
    DivisionRange("D Division", 24.0, 54.0),
]

POINTS_EXAMPLE = [
    DivisionRange("A Division", 24, None),
    DivisionRange("B Division", 18, 23),
    DivisionRange("C Division", 12, 17),
    DivisionRange("D Division", 0, 11),
]


def assign_by_ranges(values: dict[int, float | None], ranges: list[DivisionRange]) -> dict[int, str | None]:
    out: dict[int, str | None] = {}
    for pid, v in values.items():
        out[pid] = None if v is None else next((r.name for r in ranges if r.contains(v)), None)
    return out


def auto_flights(
    values: dict[int, float],
    count: int,
    names: list[str] | None = None,
    lower_is_better: bool = True,
) -> dict[int, str]:
    """Split players into ``count`` approximately equal-sized flights.

    Handicaps: lower is better (A flight = lowest handicaps).
    Points quotas: higher is better, pass ``lower_is_better=False``.
    """
    if count < 1:
        raise ValueError("Flight count must be at least 1")
    names = names or [f"{chr(ord('A') + i)} Flight" for i in range(count)]
    ordered = sorted(values, key=lambda pid: (values[pid] if lower_is_better else -values[pid], pid))
    n = len(ordered)
    base, extra = divmod(n, count)
    out: dict[int, str] = {}
    i = 0
    for f in range(count):
        size = base + (1 if f < extra else 0)
        for pid in ordered[i : i + size]:
            out[pid] = names[f]
        i += size
    return out
