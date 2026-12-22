"""Pairings and tee times (architecture module 09)."""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime, timedelta


def group_sizes(n: int, max_size: int = 4) -> list[int]:
    """Groups of ``max_size`` with no group smaller than max_size - 1 where possible.

    10 golfers -> [4, 3, 3]; 9 -> [3, 3, 3]; 6 -> [3, 3]; 5 -> [3, 2]."""
    if n <= 0:
        return []
    groups = -(-n // max_size)
    base, extra = divmod(n, groups)
    return [base + 1] * extra + [base] * (groups - extra)


def make_groups(
    players: dict[int, float],
    mode: str = "random",
    max_size: int = 4,
    seed: int | None = None,
    together: list[list[int]] | None = None,
) -> list[list[int]]:
    """players: player_id -> handicap (or quota). Modes: random, similar, balanced.

    together: players who asked to play in the same group. Each such group is placed whole first
    (in the fullest group it fits), then everyone else fills the remaining places by the mode."""
    if mode not in ("random", "similar", "balanced"):
        raise ValueError("mode must be random, similar or balanced")
    rng = random.Random(seed)
    sizes = group_sizes(len(players), max_size)
    groups: list[list[int]] = [[] for _ in sizes]
    units = [[p for p in u if p in players] for u in (together or [])]
    units = [u for u in units if len(u) > 1]
    placed = {p for u in units for p in u}
    if mode == "random":
        rng.shuffle(units)
    for unit in sorted(units, key=len, reverse=True):
        room = [i for i in range(len(groups)) if sizes[i] - len(groups[i]) >= len(unit)]
        if room:  # the group with the least room left that still fits them
            i = min(room, key=lambda i: (sizes[i] - len(groups[i]), i))
        else:  # no group has room for them all: they still play together, in the emptiest group
            i = max(range(len(groups)), key=lambda i: (sizes[i] - len(groups[i]), -i))
        groups[i].extend(unit)
    free = lambda i: sizes[i] - len(groups[i])  # noqa: E731
    singles = [p for p in players if p not in placed]
    if mode == "random":
        rng.shuffle(singles)
    else:
        singles.sort(key=lambda p: (players[p], p))
    if mode == "balanced":
        # snake draft so each group gets one golfer from each ability band (A/B/C/D)
        snake = list(range(len(groups))) + list(reversed(range(len(groups))))
        k = 0
        for pid in singles:
            while free(snake[k % len(snake)]) <= 0:
                k += 1
            groups[snake[k % len(snake)]].append(pid)
            k += 1
    else:
        i = 0
        for pid in singles:
            while free(i) <= 0:
                i += 1
            groups[i].append(pid)
    return [g for g in groups if g]


@dataclass
class TeeAssignment:
    group_number: int
    player_ids: list[int]
    tee_time: datetime | None
    starting_hole: int
    starting_label: str


def assign_tee_times(
    groups: list[list[int]], start: datetime, interval_minutes: int = 10
) -> list[TeeAssignment]:
    return [
        TeeAssignment(i + 1, g, start + timedelta(minutes=interval_minutes * i), 1, "1")
        for i, g in enumerate(groups)
    ]


def assign_shotgun(groups: list[list[int]], start: datetime, holes: int = 18) -> list[TeeAssignment]:
    """Shotgun start; when there are more groups than holes, use A/B groups per hole."""
    out = []
    for i, g in enumerate(groups):
        hole = i % holes + 1
        wave = i // holes
        label = f"{hole}{chr(ord('A') + wave)}" if len(groups) > holes else str(hole)
        out.append(TeeAssignment(i + 1, g, start, hole, label))
    return out


def shotgun_from_plan(groups: list[list[int]], start: datetime, plan: list[int], holes: int = 18) -> list[TeeAssignment]:
    """Shotgun start on holes chosen in advance: plan[0] is group 1's hole, and so on. Groups beyond the plan
    (or whose planned hole is not on this course) take the next holes nobody starts on."""
    wanted = [plan[i] if i < len(plan) and 1 <= plan[i] <= holes else None for i in range(len(groups))]
    free = [h for h in range(1, holes + 1) if h not in wanted]
    spare = 0
    starts: dict[int, int] = {}
    for i, hole in enumerate(wanted):
        if hole is None and free:
            hole = free.pop(0)
        elif hole is None:  # every hole is taken: share them, from hole 1
            hole = spare % holes + 1
            spare += 1
        starts[i + 1] = hole
    labels = shotgun_labels(starts)
    return [TeeAssignment(i + 1, g, start, starts[i + 1], labels[i + 1]) for i, g in enumerate(groups)]


def shotgun_labels(starts: dict[int, int]) -> dict[int, str]:
    """group number -> starting hole, to the label on the card: "10", or "10A" / "10B" when groups share a hole."""
    by_hole: dict[int, list[int]] = {}
    for group, hole in sorted(starts.items()):
        by_hole.setdefault(hole, []).append(group)
    out = {}
    for hole, groups in by_hole.items():
        for i, g in enumerate(groups):
            out[g] = f"{hole}{chr(ord('A') + i)}" if len(groups) > 1 else str(hole)
    return out
