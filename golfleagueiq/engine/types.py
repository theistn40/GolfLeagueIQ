from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class HoleInfo:
    number: int
    par: int
    stroke_index: int
    yardage: int | None = None


@dataclass
class PlayerRound:
    """One golfer's round as seen by the engine.

    ``gross`` maps hole number -> gross strokes. Holes not yet played are absent.
    ``playing_handicap`` and ``quota`` are the values locked in for the day of play.
    """

    player_id: int
    name: str
    gross: dict[int, int] = field(default_factory=dict)
    playing_handicap: int = 0
    quota: int | None = None
    division: str | None = None
    team: str | None = None

    def holes_played(self) -> int:
        return len(self.gross)


def holes_by_number(holes: list[HoleInfo]) -> dict[int, HoleInfo]:
    return {h.number: h for h in holes}
