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
) -> list[list[int]]:
    """players: player_id -> handicap (or quota). Modes: random, similar, balanced."""
    ids = list(players)
    sizes = group_sizes(len(ids), max_size)
    rng = random.Random(seed)
    if mode == "random":
        rng.shuffle(ids)
        out, i = [], 0
        for s in sizes:
            out.append(ids[i : i + s])
            i += s
        return out
    ordered = sorted(ids, key=lambda p: (players[p], p))
    if mode == "similar":
        out, i = [], 0
        for s in sizes:
            out.append(ordered[i : i + s])
            i += s
        return out
    if mode == "balanced":
        # snake draft so each group gets one golfer from each ability band (A/B/C/D)
        groups: list[list[int]] = [[] for _ in sizes]
        g_count = len(groups)
        snake = list(range(g_count)) + list(reversed(range(g_count)))
        k = 0
        for pid in ordered:
            while len(groups[snake[k % len(snake)]]) >= sizes[snake[k % len(snake)]]:
                k += 1
            groups[snake[k % len(snake)]].append(pid)
            k += 1
        return groups
    raise ValueError("mode must be random, similar or balanced")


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
