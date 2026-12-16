"""Pluggable competition formats (architecture section 16).

New golf games are added by writing a ``Competition`` subclass and registering it;
nothing else in the application needs to change. Every format reads the same
verified hole scores.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from .dogfight import DogfightConfig, score_round
from .handicap import net_scores
from .ranking import TIE_COUNTBACK, countback_tuple, rank
from .types import HoleInfo, PlayerRound


@dataclass
class ResultRow:
    player_id: int | None
    name: str
    division: str | None
    position: int
    tied: bool
    score: float               # the ranking value
    display: str               # how the score is shown on the leaderboard
    thru: int
    details: dict = field(default_factory=dict)
    team: str | None = None


class Competition(ABC):
    code: str = ""
    label: str = ""
    higher_is_better: bool = False

    def __init__(self, config: dict | None = None):
        self.config = config or {}

    @abstractmethod
    def compute(self, players: list[PlayerRound], holes: list[HoleInfo]) -> list[ResultRow]:
        ...

    def tie_rule(self) -> str:
        return self.config.get("tie_rule", "share")

    def results(self, players, holes, by_division: bool = True) -> dict[str | None, list[ResultRow]]:
        """Results grouped by division (key None = whole field when by_division is False)."""
        if not by_division:
            return {None: self.compute(players, holes)}
        groups: dict[str | None, list[PlayerRound]] = {}
        for p in players:
            groups.setdefault(p.division, []).append(p)
        return {div: self.compute(ps, holes) for div, ps in groups.items()}

    def _ranked(self, rows: list[ResultRow], per_hole: dict | None = None, hole_order=None) -> list[ResultRow]:
        tiebreak = None
        if self.tie_rule() == TIE_COUNTBACK and per_hole is not None:
            # compared in the same direction as the main score (more points / fewer strokes)
            tiebreak = lambda r: countback_tuple(per_hole[r.player_id], hole_order)  # noqa: E731
        ranked = rank(rows, key=lambda r: r.score, higher_is_better=self.higher_is_better, tiebreak=tiebreak)
        for r in ranked:
            r.item.position, r.item.tied = r.position, r.tied
        return [r.item for r in ranked]


def _fmt_to_par(v: int) -> str:
    return "E" if v == 0 else f"{v:+d}"


class GrossStrokePlay(Competition):
    code, label = "gross_stroke", "Gross Stroke Play"

    def compute(self, players, holes):
        by_no = {h.number: h for h in holes}
        rows, per_hole = [], {}
        for p in players:
            played = {h: s for h, s in p.gross.items() if h in by_no}
            to_par = sum(s - by_no[h].par for h, s in played.items())
            per_hole[p.player_id] = played
            rows.append(ResultRow(p.player_id, p.name, p.division, 0, False, to_par,
                                  _fmt_to_par(to_par), len(played), {"total": sum(played.values())}))
        return self._ranked(rows, per_hole, [h.number for h in holes])


class NetStrokePlay(Competition):
    code, label = "net_stroke", "Net Stroke Play"

    def compute(self, players, holes):
        by_no = {h.number: h for h in holes}
        rows, per_hole = [], {}
        for p in players:
            net = net_scores({h: s for h, s in p.gross.items() if h in by_no}, p.playing_handicap, holes)
            to_par = sum(s - by_no[h].par for h, s in net.items())
            per_hole[p.player_id] = net
            rows.append(ResultRow(p.player_id, p.name, p.division, 0, False, to_par,
                                  _fmt_to_par(to_par), len(net),
                                  {"total": sum(net.values()), "handicap": p.playing_handicap}))
        return self._ranked(rows, per_hole, [h.number for h in holes])


class DogfightCompetition(Competition):
    """Winner = points earned above quota, not simply the most points."""

    code, label, higher_is_better = "dogfight", "Dogfight Points", True

    def compute(self, players, holes):
        cfg = DogfightConfig.from_dict(self.config)
        rows, per_hole = [], {}
        for p in players:
            r = score_round(p, holes, cfg)
            per_hole[p.player_id] = r.hole_points
            rows.append(ResultRow(p.player_id, p.name, p.division, 0, False, r.result,
                                  _fmt_to_par(r.result) if r.result else "0", r.holes_played,
                                  {"quota": r.quota, "earned": r.earned, "hole_points": r.hole_points}))
        return self._ranked(rows, per_hole, [h.number for h in holes])


class Stableford(Competition):
    code, label, higher_is_better = "stableford", "Stableford", True
    DEFAULT = {"double_or_worse": 0, "bogey": 1, "par": 2, "birdie": 3, "eagle": 4, "albatross": 5}

    def compute(self, players, holes):
        pts_cfg = {**self.DEFAULT, **self.config.get("points", {})}
        by_no = {h.number: h for h in holes}
        net_mode = self.config.get("scoring_basis", "net") == "net"
        rows, per_hole = [], {}
        for p in players:
            scores = net_scores(p.gross, p.playing_handicap, holes) if net_mode else dict(p.gross)
            pts = {}
            for h, s in scores.items():
                d = s - by_no[h].par
                key = ("albatross" if d <= -3 else {-2: "eagle", -1: "birdie", 0: "par", 1: "bogey"}.get(d, "double_or_worse"))
                pts[h] = pts_cfg[key]
            per_hole[p.player_id] = pts
            total = sum(pts.values())
            rows.append(ResultRow(p.player_id, p.name, p.division, 0, False, total, str(total), len(pts)))
        return self._ranked(rows, per_hole, [h.number for h in holes])


class BestBall(Competition):
    """Team best ball (net by default). Players carry a ``team`` label."""

    code, label = "best_ball", "Best Ball"

    def compute(self, players, holes):
        by_no = {h.number: h for h in holes}
        net_mode = self.config.get("scoring_basis", "net") == "net"
        teams: dict[str, list[PlayerRound]] = {}
        for p in players:
            if p.team:
                teams.setdefault(p.team, []).append(p)
        rows = []
        for team, members in teams.items():
            cards = [net_scores(m.gross, m.playing_handicap, holes) if net_mode else m.gross for m in members]
            best = {}
            for h in by_no:
                vals = [c[h] for c in cards if h in c]
                if vals:
                    best[h] = min(vals)
            to_par = sum(s - by_no[h].par for h, s in best.items())
            rows.append(ResultRow(None, team, members[0].division, 0, False, to_par, _fmt_to_par(to_par),
                                  len(best), {"members": [m.player_id for m in members]}, team=team))
        return self._ranked(rows)


class MatchPlay(Competition):
    """Head-to-head net match play between pairs listed in config["matches"]."""

    code, label, higher_is_better = "match_play", "Match Play", True

    def compute(self, players, holes):
        by_id = {p.player_id: p for p in players}
        rows = []
        for a_id, b_id in self.config.get("matches", []):
            a, b = by_id.get(a_id), by_id.get(b_id)
            if not a or not b:
                continue
            diff = a.playing_handicap - b.playing_handicap
            # lower handicap plays off scratch; opponent receives the difference
            a_net = net_scores(a.gross, max(diff, 0), holes)
            b_net = net_scores(b.gross, max(-diff, 0), holes)
            score = 0
            for h in sorted(set(a_net) & set(b_net)):
                score += (a_net[h] < b_net[h]) - (a_net[h] > b_net[h])
            thru = len(set(a_net) & set(b_net))
            for p, s in ((a, score), (b, -score)):
                disp = "AS" if s == 0 else (f"{abs(s)} UP" if s > 0 else f"{abs(s)} DN")
                rows.append(ResultRow(p.player_id, p.name, p.division, 0, False, s, disp, thru,
                                      {"opponent": b.player_id if p is a else a.player_id}))
        return self._ranked(rows)


REGISTRY: dict[str, type[Competition]] = {
    c.code: c for c in (GrossStrokePlay, NetStrokePlay, DogfightCompetition, Stableford, BestBall, MatchPlay)
}


def get_competition(code: str, config: dict | None = None) -> Competition:
    try:
        return REGISTRY[code](config)
    except KeyError as exc:
        raise ValueError(f"Unknown competition type {code!r}. Available: {sorted(REGISTRY)}") from exc
