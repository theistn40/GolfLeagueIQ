"""Dogfight points competition engine (architecture section 7).

Points per hole are configurable by the league administrator. The defaults are the
values specified in the architecture document (bogey 0, albatross 4 provisional).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .handicap import net_scores
from .types import HoleInfo, PlayerRound, holes_by_number

GROSS = "gross"
NET = "net"


@dataclass
class DogfightPoints:
    triple_bogey_or_worse: int = 0
    double_bogey: int = 0
    bogey: int = 0
    par: int = 1
    birdie: int = 2
    eagle: int = 3
    albatross: int = 4  # also applied to anything better than albatross

    def for_relative(self, to_par: int) -> int:
        if to_par <= -3:
            return self.albatross
        return {
            -2: self.eagle,
            -1: self.birdie,
            0: self.par,
            1: self.bogey,
            2: self.double_bogey,
        }.get(to_par, self.triple_bogey_or_worse)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict | None) -> "DogfightPoints":
        data = data or {}
        return cls(**{k: int(v) for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class DogfightConfig:
    points: DogfightPoints
    scoring_basis: str = GROSS  # "gross" or "net"
    max_strokes_per_hole: int | None = None

    @classmethod
    def from_dict(cls, data: dict | None) -> "DogfightConfig":
        data = data or {}
        return cls(
            points=DogfightPoints.from_dict(data.get("points")),
            scoring_basis=data.get("scoring_basis", GROSS),
            max_strokes_per_hole=data.get("max_strokes_per_hole"),
        )

    def to_dict(self) -> dict:
        return {
            "points": self.points.to_dict(),
            "scoring_basis": self.scoring_basis,
            "max_strokes_per_hole": self.max_strokes_per_hole,
        }


@dataclass
class DogfightRound:
    player_id: int
    name: str
    division: str | None
    quota: int
    earned: int
    holes_played: int
    hole_points: dict[int, int]

    @property
    def result(self) -> int:
        return self.earned - self.quota


def hole_points(
    player: PlayerRound, holes: list[HoleInfo], config: DogfightConfig
) -> dict[int, int]:
    by_no = holes_by_number(holes)
    if config.scoring_basis == NET:
        scores = net_scores(player.gross, player.playing_handicap, holes, config.max_strokes_per_hole)
    else:
        scores = dict(player.gross)
    return {
        hole: config.points.for_relative(score - by_no[hole].par)
        for hole, score in scores.items()
        if hole in by_no
    }


def score_round(player: PlayerRound, holes: list[HoleInfo], config: DogfightConfig) -> DogfightRound:
    pts = hole_points(player, holes, config)
    return DogfightRound(
        player_id=player.player_id,
        name=player.name,
        division=player.division,
        quota=player.quota or 0,
        earned=sum(pts.values()),
        holes_played=len(pts),
        hole_points=pts,
    )


def double_compensation_warning(scoring_basis: str, quota_method: str) -> str | None:
    """Section 7: avoid unintentionally compensating a golfer twice."""
    if scoring_basis == NET and quota_method == "handicap_based":
        return (
            "Net handicap scoring combined with a handicap-based quota compensates golfers "
            "twice for playing ability. Confirm this is intentional."
        )
    return None
