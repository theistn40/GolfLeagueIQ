"""Skins competition engine (architecture section 9).

Evaluates every eligible golfer playing that day regardless of foursome, starting hole,
tee time or division. Results are provisional for a hole until every eligible golfer
has a score recorded on it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .handicap import net_scores
from .payouts import split_evenly
from .types import HoleInfo, PlayerRound

QUALIFY = {"any": 99, "par": 0, "birdie": -1, "eagle": -2}


@dataclass
class SkinsConfig:
    scoring_basis: str = "gross"         # gross | net
    minimum_qualifying: str = "birdie"   # any | par | birdie | eagle
    carryover: bool = False
    weighting: str = "equal"             # equal | weighted (birdie 1 unit, eagle 2, ...)
    max_strokes_per_hole: int | None = 1
    field: str = "all"                   # all | division
    hole_in_one_award: bool = False

    @classmethod
    def from_dict(cls, data: dict | None) -> "SkinsConfig":
        data = data or {}
        cfg = cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
        if cfg.minimum_qualifying not in QUALIFY:
            raise ValueError(f"minimum_qualifying must be one of {sorted(QUALIFY)}")
        return cfg


@dataclass
class HoleSkin:
    hole: int
    par: int
    winner_id: int | None
    winner_name: str | None
    winning_score: int | None
    units: int  # skin units awarded on this hole (incl. carryover), 0 if none
    status: str  # "won" | "cut" | "no_skin" | "pending"
    provisional: bool
    qualifying_counts: dict[str, int] = field(default_factory=dict)  # {"birdie": 3, "eagle": 1}
    carried_in: int = 0


@dataclass
class SkinsResult:
    holes: list[HoleSkin]
    pool_cents: int
    total_units: int
    value_per_unit_cents: int
    payouts: dict[int, int]  # player_id -> cents
    skins_won: dict[int, int]  # player_id -> skin units
    unawarded_cents: int
    hole_in_ones: list[tuple[int, int]]  # (player_id, hole)


def _label(to_par: int) -> str:
    return {-1: "birdie", -2: "eagle", 0: "par"}.get(to_par, "albatross" if to_par <= -3 else "other")


def calculate_skins(
    players: list[PlayerRound],
    holes: list[HoleInfo],
    config: SkinsConfig,
    pool_cents: int = 0,
) -> SkinsResult:
    threshold = QUALIFY[config.minimum_qualifying]
    if config.scoring_basis == "net":
        scores = {
            p.player_id: net_scores(p.gross, p.playing_handicap, holes, config.max_strokes_per_hole)
            for p in players
        }
    else:
        scores = {p.player_id: dict(p.gross) for p in players}
    names = {p.player_id: p.name for p in players}

    results: list[HoleSkin] = []
    carry = 0
    hole_in_ones: list[tuple[int, int]] = []
    for hole in sorted(holes, key=lambda h: h.number):
        entries = {pid: s[hole.number] for pid, s in scores.items() if hole.number in s}
        provisional = len(entries) < len(players)
        for p in players:
            if p.gross.get(hole.number) == 1:
                hole_in_ones.append((p.player_id, hole.number))
        qualifying = {pid: sc for pid, sc in entries.items() if sc - hole.par <= threshold}
        counts: dict[str, int] = {}
        for sc in qualifying.values():
            lbl = _label(sc - hole.par)
            counts[lbl] = counts.get(lbl, 0) + 1
        base_units = 1
        if not qualifying:
            status, winner, best = ("pending" if provisional else "no_skin"), None, None
            units = 0
        else:
            best = min(qualifying.values())
            low = [pid for pid, sc in qualifying.items() if sc == best]
            if len(low) == 1:
                status, winner = "won", low[0]
                if config.weighting == "weighted":
                    base_units = max(1, hole.par - best)
                units = base_units + carry
            else:
                status, winner, units = "cut", None, 0
        carried_in = carry
        if status == "won":
            carry = 0
        elif config.carryover and status in ("cut", "no_skin"):
            carry += 1
        results.append(
            HoleSkin(
                hole=hole.number,
                par=hole.par,
                winner_id=winner,
                winner_name=names.get(winner) if winner else None,
                winning_score=best if status == "won" else None,
                units=units,
                status=status,
                provisional=provisional,
                qualifying_counts=counts,
                carried_in=carried_in,
            )
        )

    skins_won: dict[int, int] = {}
    for r in results:
        if r.winner_id is not None:
            skins_won[r.winner_id] = skins_won.get(r.winner_id, 0) + r.units
    total_units = sum(skins_won.values())
    payouts: dict[int, int] = {}
    unawarded = pool_cents
    per_unit = 0
    if total_units:
        per_unit = pool_cents // total_units
        # distribute pool exactly to the cent; leftover cents go to golfers in id order
        ordered = sorted(skins_won)
        weights = [skins_won[pid] for pid in ordered]
        amounts = split_weighted(pool_cents, weights)
        payouts = dict(zip(ordered, amounts))
        unawarded = pool_cents - sum(amounts)
    return SkinsResult(
        holes=results,
        pool_cents=pool_cents,
        total_units=total_units,
        value_per_unit_cents=per_unit,
        payouts=payouts,
        skins_won=skins_won,
        unawarded_cents=unawarded,
        hole_in_ones=hole_in_ones,
    )


def split_weighted(total_cents: int, weights: list[int]) -> list[int]:
    """Split total by integer weights, exact to the cent (largest remainder)."""
    if not weights or sum(weights) == 0:
        return [0] * len(weights)
    units = sum(weights)
    per_unit = split_evenly(total_cents, units)
    out, i = [], 0
    for w in weights:
        out.append(sum(per_unit[i : i + w]))
        i += w
    return out
