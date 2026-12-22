"""Dogfight points competition engine (architecture section 7).

Two scoring methods:

* ``make_points``: points = 108 minus the gross score, plus 1 per birdie and 2 per eagle or better.
  Each player has a number of points to make; the game score is the points over it. Players are
  flighted by tees and by points to make.
* ``per_hole``: a point value for each result on a hole.

Points per hole are configurable by the league administrator. The defaults are the
values specified in the architecture document (bogey 0, albatross 4 provisional).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .handicap import net_scores
from .types import HoleInfo, PlayerRound, holes_by_number

GROSS = "gross"
NET = "net"

PER_HOLE = "per_hole"
MAKE_POINTS = "make_points"
METHODS = (PER_HOLE, MAKE_POINTS)
POINTS_BASE = 6  # per hole: 108 over 18 holes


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
    method: str = PER_HOLE  # rules saved before make_points existed keep scoring per hole
    birdie_bonus: int = 1
    eagle_bonus: int = 2
    flight_cutoff: int = 28  # A flight makes this many or more
    flight_tees: list[list[str]] = field(default_factory=lambda: [["White", "Blue"], ["Silver"]])

    @property
    def make_points(self) -> bool:
        return self.method == MAKE_POINTS

    @classmethod
    def from_dict(cls, data: dict | None) -> "DogfightConfig":
        data = data or {}
        method = data.get("method", PER_HOLE)
        if method not in METHODS:
            raise ValueError(f"Unknown Dogfight scoring method {method!r}; choose from {METHODS}")
        cfg = cls(
            points=DogfightPoints.from_dict(data.get("points")),
            # points to make already allow for ability, so this method always counts gross scores
            scoring_basis=GROSS if method == MAKE_POINTS else data.get("scoring_basis", GROSS),
            max_strokes_per_hole=data.get("max_strokes_per_hole"),
            method=method,
        )
        for k in ("birdie_bonus", "eagle_bonus", "flight_cutoff"):
            if data.get(k) is not None:
                setattr(cfg, k, int(data[k]))
        if data.get("flight_tees") is not None:
            cfg.flight_tees = [[str(n).strip() for n in g if str(n).strip()] for g in data["flight_tees"]]
            cfg.flight_tees = [g for g in cfg.flight_tees if g]
        return cfg

    def hole_value(self, to_par: int) -> int:
        """make_points: a par is 2 and each stroke is one point, plus the birdie or eagle bonus."""
        bonus = self.eagle_bonus if to_par <= -2 else self.birdie_bonus if to_par == -1 else 0
        return 2 - to_par + bonus

    def flight(self, tee_name: str, points_to_make: int) -> str:
        """Tees listed together share a flight; any other tees are flighted on their own."""
        tee = tee_name.strip()
        group = next((g for g in self.flight_tees if tee.lower() in [n.lower() for n in g]), [tee])
        return f"{'/'.join(group)} {'A' if points_to_make >= self.flight_cutoff else 'B'}"

    def to_dict(self) -> dict:
        return {
            "points": self.points.to_dict(),
            "scoring_basis": self.scoring_basis,
            "max_strokes_per_hole": self.max_strokes_per_hole,
            "method": self.method,
            "birdie_bonus": self.birdie_bonus,
            "eagle_bonus": self.eagle_bonus,
            "flight_cutoff": self.flight_cutoff,
            "flight_tees": self.flight_tees,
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
        hole: (config.hole_value if config.make_points else config.points.for_relative)(score - by_no[hole].par)
        for hole, score in scores.items()
        if hole in by_no
    }


def score_round(player: PlayerRound, holes: list[HoleInfo], config: DogfightConfig) -> DogfightRound:
    pts = hole_points(player, holes, config)
    earned = sum(pts.values())
    if config.make_points and holes and len(pts) == len(holes):
        # exactly 108 minus the score, also when the course is not a par 72 (54 on 9 holes)
        earned += sum(POINTS_BASE - 2 - h.par for h in holes)
    return DogfightRound(
        player_id=player.player_id,
        name=player.name,
        division=player.division,
        quota=player.quota or 0,
        earned=earned,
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
