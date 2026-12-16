"""Individual golfer statistics and season standings (architecture sections 12-13)."""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import mean

from .ranking import rank


@dataclass
class RoundRecord:
    """A closed round as stored for statistics (values locked on the day of play)."""

    golfer_id: int
    name: str
    organization_id: int
    event_id: int
    course_id: int | None
    gross_total: int
    net_total: int | None
    holes: int
    to_par_counts: dict[int, int]       # strokes relative to par -> count of holes
    dogfight_points: int | None = None
    quota: int | None = None
    skins_won: int = 0
    game_winnings_cents: int = 0
    skins_winnings_cents: int = 0
    entry_fees_cents: int = 0
    handicap_index: float | None = None
    division: str | None = None
    division_win: bool = False


def tally_to_par(gross: dict[int, int], pars: dict[int, int]) -> dict[int, int]:
    out: dict[int, int] = {}
    for h, s in gross.items():
        d = s - pars[h]
        out[d] = out.get(d, 0) + 1
    return out


@dataclass
class GolferStats:
    rounds: int = 0
    gross_average: float | None = None
    net_average: float | None = None
    eagles_or_better: int = 0
    birdies: int = 0
    pars: int = 0
    bogeys: int = 0
    double_or_worse: int = 0
    dogfight_points: int = 0
    points_vs_quota: int = 0
    skins_won: int = 0
    game_winnings_cents: int = 0
    skins_winnings_cents: int = 0
    entry_fees_cents: int = 0
    division_championships: int = 0
    by_organization: dict[int, dict] = field(default_factory=dict)

    @property
    def net_financial_cents(self) -> int:
        return self.game_winnings_cents + self.skins_winnings_cents - self.entry_fees_cents


def golfer_stats(records: list[RoundRecord]) -> GolferStats:
    s = GolferStats(rounds=len(records))
    full = [r for r in records if r.holes == 18]
    if full:
        s.gross_average = round(mean(r.gross_total for r in full), 2)
        nets = [r.net_total for r in full if r.net_total is not None]
        s.net_average = round(mean(nets), 2) if nets else None
    for r in records:
        for d, c in r.to_par_counts.items():
            if d <= -2:
                s.eagles_or_better += c
            elif d == -1:
                s.birdies += c
            elif d == 0:
                s.pars += c
            elif d == 1:
                s.bogeys += c
            else:
                s.double_or_worse += c
        if r.dogfight_points is not None:
            s.dogfight_points += r.dogfight_points
            s.points_vs_quota += r.dogfight_points - (r.quota or 0)
        s.skins_won += r.skins_won
        s.game_winnings_cents += r.game_winnings_cents
        s.skins_winnings_cents += r.skins_winnings_cents
        s.entry_fees_cents += r.entry_fees_cents
        s.division_championships += int(r.division_win)
        org = s.by_organization.setdefault(r.organization_id, {"rounds": 0, "net_cents": 0, "skins": 0})
        org["rounds"] += 1
        org["skins"] += r.skins_won
        org["net_cents"] += r.game_winnings_cents + r.skins_winnings_cents - r.entry_fees_cents
    return s


# ---- season standings -------------------------------------------------------

STANDING_BASES = {
    # code: (label, value function over a golfer's records, higher_is_better, aggregate)
    "dogfight_cumulative": ("Season Dogfight champion", lambda r: (r.dogfight_points or 0) - (r.quota or 0), True, "sum"),
    "dogfight_average": ("Average Dogfight champion", lambda r: (r.dogfight_points or 0) - (r.quota or 0), True, "avg"),
    "gross_average": ("Gross scoring champion", lambda r: r.gross_total, False, "avg"),
    "net_average": ("Net scoring champion", lambda r: r.net_total, False, "avg"),
    "birdies": ("Birdie champion", lambda r: r.to_par_counts.get(-1, 0), True, "sum"),
    "eagles": ("Eagle champion", lambda r: sum(c for d, c in r.to_par_counts.items() if d <= -2), True, "sum"),
    "skins": ("Skins champion", lambda r: r.skins_won, True, "sum"),
    "attendance": ("Attendance champion", lambda r: 1, True, "sum"),
}


@dataclass
class StandingRow:
    golfer_id: int
    name: str
    position: int
    tied: bool
    value: float
    rounds: int
    qualified: bool


def season_standings(
    records: list[RoundRecord],
    basis: str,
    minimum_rounds: int = 0,
    dropped_rounds: int = 0,
    division: str | None = None,
) -> list[StandingRow]:
    if basis not in STANDING_BASES:
        raise ValueError(f"Unknown standings basis {basis!r}; choose from {sorted(STANDING_BASES)}")
    _, fn, higher, agg = STANDING_BASES[basis]
    if basis in ("gross_average", "net_average"):
        records = [r for r in records if r.holes == 18]
    if division:
        records = [r for r in records if r.division == division]
    by_golfer: dict[int, list[RoundRecord]] = {}
    for r in records:
        by_golfer.setdefault(r.golfer_id, []).append(r)
    rows = []
    for gid, recs in by_golfer.items():
        values = [v for v in (fn(r) for r in recs) if v is not None]
        if not values:
            continue
        if dropped_rounds and len(values) > dropped_rounds:
            values = sorted(values, reverse=higher)[: len(values) - dropped_rounds]
        value = sum(values) if agg == "sum" else round(sum(values) / len(values), 2)
        rows.append(StandingRow(gid, recs[0].name, 0, False, value, len(recs), len(recs) >= minimum_rounds))
    qualified = [r for r in rows if r.qualified]
    ranked = rank(qualified, key=lambda r: r.value, higher_is_better=higher)
    for rr in ranked:
        rr.item.position, rr.item.tied = rr.position, rr.tied
    unq = sorted((r for r in rows if not r.qualified), key=lambda r: r.name)
    return [r.item for r in ranked] + unq
